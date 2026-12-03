<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import MemberCredential from './MemberCredential.vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useFormat } from '@/composables/useFormat';
import { useToast } from '@/composables/useToast';
import type { DrawerPayloadMap, KeyValueItem, SegmentedOption } from '@/types/ui';
import {
  cleanBaseUrl,
  formatMemberPermsSummary,
  generateClientPayload,
  inspectMcpBaseUrl,
  MCP_CLIENTS,
  pickDefaultMcpBaseUrl,
  type McpClientId,
  type McpOsMode,
} from './mcpInstallers';

const props = defineProps<{
  payload: DrawerPayloadMap['member-token'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { mcpBaseUrl, gitnexusEnabled, writeEnabled } = useAuth();
const { formatDateTime, formatNumber, formatRelativeTime } = useFormat();
const { copyText } = useToast();

const osOptions: SegmentedOption<McpOsMode>[] = [
  { value: 'unix', label: 'macOS / Linux' },
  { value: 'ps', label: 'Windows PowerShell' },
];

const selectedClient = ref<McpClientId>('claude');
const os = ref<McpOsMode>('unix');
const baseUrl = ref('');

const member = computed(() => props.payload.member);

function getDefaultBaseUrl(): string {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return pickDefaultMcpBaseUrl(mcpBaseUrl.value, origin);
}

watch(
  () => props.payload.member.name,
  () => {
    selectedClient.value = 'claude';
    baseUrl.value = getDefaultBaseUrl();
  },
  { immediate: true },
);

const fullHash = computed(() => member.value.sha256 || '');

const sourceText = computed(() => {
  if (member.value.source === 'file') return 'tokens.json（原子写入 · 热生效）';
  if (member.value.source === 'env') return 'ELK_HTTP_TOKENS 环境变量（只读）';
  return '旧版配置文件（只读）';
});

const permSummary = computed(() =>
  formatMemberPermsSummary(member.value.code, member.value.prod, member.value.admin),
);

const kvItems = computed<KeyValueItem[]>(() => {
  const m = member.value;
  const lastSeenText = m.last_seen
    ? `${formatRelativeTime(m.last_seen)}（${formatDateTime(m.last_seen)}）`
    : '暂无记录';
  return [
    { label: '成员名', value: m.name, mono: true },
    { label: '配置来源', value: sourceText.value },
    { label: '权限范围', value: permSummary.value },
    { label: '短指纹', value: m.fingerprint ? `${m.fingerprint}…` : '—', mono: true },
    { label: '近 7 天调用', value: `${formatNumber(m.calls)} 次`, mono: true, num: true },
    { label: '最近活跃', value: lastSeenText },
  ];
});

const effectiveBaseUrl = computed(() =>
  cleanBaseUrl(baseUrl.value, getDefaultBaseUrl()),
);
const baseUrlCheck = computed(() => inspectMcpBaseUrl(effectiveBaseUrl.value));

const clientPayload = computed(() =>
  generateClientPayload({
    memberName: member.value.name,
    token: '',
    baseUrl: effectiveBaseUrl.value,
    memberCode: member.value.code,
    memberProd: member.value.prod,
    memberAdmin: member.value.admin,
    includeGitnexus: Boolean(member.value.code && gitnexusEnabled.value),
    tokenMode: 'env',
    os: os.value,
    client: selectedClient.value,
    ccsApps: ['claude', 'codex', 'gemini'],
  }),
);

function handleEdit(): void {
  const m = member.value;
  emit('close');
  props.payload.onEdit?.(m);
}

function handleRotate(): void {
  const m = member.value;
  const snippetOnly = m.source !== 'file';
  emit('close');
  props.payload.onRotate?.(m, snippetOnly);
}
</script>

<template>
  <SlideDrawer
    embedded
    :title="`成员 Token 信息 · ${member.name}`"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <!-- Header Summary -->
    <div class="row">
      <div class="flex gap-2">
        <strong class="mono text-lg">{{ member.name }}</strong>
        <StatusBadge v-if="member.disabled" tone="error">已禁用</StatusBadge>
        <StatusBadge v-else tone="success" dot>启用中</StatusBadge>
        <StatusBadge :tone="member.source === 'file' ? 'default' : 'warning'">
          {{ member.source === 'file' ? 'tokens.json' : member.source === 'env' ? 'ENV 只读' : '旧版配置' }}
        </StatusBadge>
      </div>
      <div class="flex gap-1">
        <StatusBadge v-if="member.admin" tone="info">admin</StatusBadge>
        <StatusBadge v-if="member.prod" tone="error">prod</StatusBadge>
        <StatusBadge v-if="member.code" tone="success">code</StatusBadge>
      </div>
    </div>

    <MemberCredential
      :key="member.source + ':' + member.name + ':' + member.version"
      :member="member"
      @saved="payload.onSaved?.()"
    />

    <!-- Full SHA-256 Hash Bar -->
    <div class="stack-sm">
      <div class="row">
        <h3>Token SHA-256 哈希</h3>
        <button
          v-if="fullHash"
          type="button"
          class="btn btn-sm"
          @click="copyText(fullHash, 'SHA-256 哈希')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制哈希</span>
        </button>
      </div>
      <div class="token-bar">
        <div class="flex-nowrap min-w-0 flex-1">
          <span class="token-bar-label">SHA-256</span>
          <code class="mono text-xs truncate">
            {{ fullHash || (member.fingerprint ? `${member.fingerprint}…` : '未配置') }}
          </code>
        </div>
        <span class="token-bar-perm">{{ permSummary }}</span>
      </div>
    </div>

    <!-- Metadata KV -->
    <div class="panel panel-pad">
      <KeyValueGrid :items="kvItems" />
    </div>

    <!-- Env-mode Client Config Preview -->
    <div class="stack-sm">
      <div class="row">
        <h3>客户端接入配置（环境变量模式 · ${ELK_MCP_TOKEN}）</h3>
        <SegmentedControl v-model="os" :options="osOptions" compact />
      </div>

      <div class="mcp-url-row">
        <label class="field-label shrink-0" for="member-mcp-base-url">MCP 服务地址</label>
        <div class="flex-nowrap flex-1 min-w-0">
          <input
            id="member-mcp-base-url"
            v-model="baseUrl"
            type="text"
            class="mono flex-1 min-w-0"
            placeholder="https://elk-mcp.example.com"
          />
          <span class="muted mono text-xs shrink-0">/mcp</span>
        </div>
      </div>

      <NoticeBanner v-if="baseUrlCheck.warning" tone="warn">
        <span>{{ baseUrlCheck.warning }}</span>
      </NoticeBanner>

      <div class="mcp-client-grid" role="tablist" aria-label="选择 MCP 客户端">
        <button
          v-for="item in MCP_CLIENTS"
          :key="item.id"
          type="button"
          role="tab"
          :aria-selected="selectedClient === item.id"
          class="mcp-client-tab"
          :class="{ active: selectedClient === item.id }"
          @click="selectedClient = item.id"
        >
          {{ item.label }}
        </button>
      </div>

      <div class="mcp-code-card">
        <div class="mcp-code-head">
          <div class="flex gap-2 min-w-0">
            <span class="font-semibold text-fg text-sm truncate">
              {{ clientPayload.primaryTitle }}
            </span>
            <StatusBadge tone="info">无需明文</StatusBadge>
          </div>
          <button
            type="button"
            class="btn btn-sm shrink-0"
            @click="copyText(clientPayload.primaryCode, clientPayload.primaryTitle)"
          >
            <AppIcon name="copy" size="sm" />
            <span>复制命令</span>
          </button>
        </div>
        <CodeViewer :content="clientPayload.primaryCode" />
      </div>

      <details class="mcp-details">
        <summary class="mcp-details-summary">
          <span>{{ clientPayload.secondaryTitle }}</span>
          <span class="muted text-xs">点击展开</span>
        </summary>
        <div class="mcp-details-body">
          <div class="mcp-details-bar">
            <span class="mono muted text-xs truncate">{{ clientPayload.configPath }}</span>
            <button
              type="button"
              class="btn btn-sm shrink-0"
              @click="copyText(clientPayload.secondaryCode, '配置文件片段')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制片段</span>
            </button>
          </div>
          <CodeViewer :content="clientPayload.secondaryCode" />
        </div>
      </details>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">
        关闭
      </button>
      <button
        v-if="member.source === 'file'"
        type="button"
        class="btn"
        :disabled="!writeEnabled"
        @click="handleEdit"
      >
        编辑权限
      </button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="!writeEnabled"
        @click="handleRotate"
      >
        <AppIcon name="key" size="sm" />
        <span>{{ member.source === 'file' ? '轮换并生成新明文 Token →' : '导出迁移配置片段 →' }}</span>
      </button>
    </template>
  </SlideDrawer>
</template>
