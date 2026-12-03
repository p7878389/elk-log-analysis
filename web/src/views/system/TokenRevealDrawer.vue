<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import type { DrawerPayloadMap, SegmentedOption } from '@/types/ui';
import {
  buildCcSwitchLink,
  buildEnvSetupCommand,
  buildMemberHandoffText,
  CCSWITCH_APPS,
  cleanBaseUrl,
  formatMemberPermsSummary,
  generateClientPayload,
  inspectMcpBaseUrl,
  MCP_CLIENTS,
  pickDefaultMcpBaseUrl,
  type CcSwitchApp,
  type McpClientId,
  type McpInstallOptions,
  type McpOsMode,
  type McpTokenMode,
} from './mcpInstallers';

const props = withDefaults(
  defineProps<{
    payload: DrawerPayloadMap['token-reveal'];
    canGoBack?: boolean;
    fullPage?: boolean;
  }>(),
  {
    canGoBack: false,
    fullPage: false,
  },
);

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { mcpBaseUrl, gitnexusEnabled } = useAuth();
const { copyText } = useToast();

const tokenModeOptions: SegmentedOption<McpTokenMode>[] = [
  { value: 'inline', label: '开箱即用（含明文 Token）' },
  { value: 'env', label: '环境变量（${ELK_MCP_TOKEN}）' },
];

const osOptions: SegmentedOption<McpOsMode>[] = [
  { value: 'unix', label: 'macOS / Linux' },
  { value: 'ps', label: 'Windows PowerShell' },
];

const baseUrl = ref('');
const includeGitnexus = ref(false);
const tokenMode = ref<McpTokenMode>('inline');
const os = ref<McpOsMode>('unix');
const selectedClient = ref<McpClientId>('claude');
const ccsApps = ref<CcSwitchApp[]>(['claude', 'codex', 'gemini']);

function getDefaultBaseUrl(): string {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return pickDefaultMcpBaseUrl(mcpBaseUrl.value, origin);
}

watch(
  () => props.payload,
  (p) => {
    baseUrl.value = getDefaultBaseUrl();
    includeGitnexus.value = Boolean(p.code && gitnexusEnabled.value);
    tokenMode.value = 'inline';
    selectedClient.value = 'claude';
    ccsApps.value = ['claude', 'codex', 'gemini'];
  },
  { immediate: true },
);

const permSummary = computed(() =>
  formatMemberPermsSummary(
    props.payload.code,
    props.payload.prod,
    props.payload.admin,
  ),
);

const installOptions = computed<McpInstallOptions>(() => ({
  memberName: props.payload.name,
  token: props.payload.token,
  baseUrl: cleanBaseUrl(baseUrl.value, getDefaultBaseUrl()),
  memberCode: Boolean(props.payload.code),
  memberProd: Boolean(props.payload.prod),
  memberAdmin: Boolean(props.payload.admin),
  includeGitnexus: includeGitnexus.value && Boolean(props.payload.code),
  tokenMode: tokenMode.value,
  os: os.value,
  client: selectedClient.value,
  ccsApps: ccsApps.value,
}));

const clientPayload = computed(() => generateClientPayload(installOptions.value));
const baseUrlCheck = computed(() => inspectMcpBaseUrl(installOptions.value.baseUrl));
const envSetupCmd = computed(() =>
  buildEnvSetupCommand(props.payload.token, os.value),
);
const ccsLink = computed(() => buildCcSwitchLink(installOptions.value));

const formattedTokensSnippet = computed(() => {
  if (!props.payload.snippet) return '';
  return JSON.stringify(props.payload.snippet, null, 2);
});

const drawerTitle = computed(() =>
  props.payload.token
    ? `成员凭据与一键安装 · ${props.payload.name}`
    : `配置片段 · ${props.payload.name}`,
);

function toggleCcsApp(app: CcSwitchApp, checked: boolean): void {
  const next = new Set(ccsApps.value);
  if (checked) {
    next.add(app);
  } else {
    next.delete(app);
  }
  ccsApps.value = CCSWITCH_APPS.map((item) => item.id).filter((id) => next.has(id));
}

function handleCopyHandoff(): void {
  const text = buildMemberHandoffText(installOptions.value);
  void copyText(text, '完整成员安装指引');
}
</script>

<template>
  <!-- Full-Page 2-Column Onboarding Wizard Mode (default when invoked from Members) -->
  <div v-if="fullPage" class="stack-lg">
    <div class="row">
      <div class="flex gap-2">
        <button type="button" class="btn btn-sm" @click="emit('close')">
          ← 返回成员列表
        </button>
        <h1>{{ drawerTitle }}</h1>
        <StatusBadge v-if="payload.applied" tone="success" dot>已生效</StatusBadge>
        <StatusBadge v-else tone="warning" dot>未自动写入</StatusBadge>
      </div>
      <div class="flex gap-2">
        <span v-if="payload.token" class="muted text-xs">
          离开后自动隐藏明文
        </span>
        <button
          v-if="payload.token"
          id="copy-handoff-btn"
          type="button"
          class="btn btn-primary"
          @click="handleCopyHandoff"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制完整指引（直接发给成员）</span>
        </button>
        <button
          v-else-if="!payload.applied && formattedTokensSnippet"
          type="button"
          class="btn btn-primary"
          @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制配置片段</span>
        </button>
        <button type="button" class="btn" @click="emit('close')">
          完成
        </button>
      </div>
    </div>

    <NoticeBanner v-if="!payload.applied" tone="warn">
      <span>
        当前 <span class="mono">tokens.json</span> 未开启自动写入，成员
        <strong class="mono">{{ payload.name }}</strong> 的变更尚未生效。请手动将右侧配置片段加入
        <span class="mono">tokens.json</span>。
      </span>
    </NoticeBanner>

    <div v-if="payload.token" class="wizard-grid">
      <!-- Left Column: Credentials & Options -->
      <div class="stack">
        <section class="panel panel-pad stack">
          <div class="row">
            <h2>1. 成员明文凭据</h2>
            <button
              id="copy-raw-token-btn"
              type="button"
              class="btn btn-sm"
              @click="copyText(payload.token, '原始 Token')"
            >
              <AppIcon name="copy" size="sm" />
              <span>仅复制 Token</span>
            </button>
          </div>
          <p class="muted text-xs">
            请选择成员使用的 AI 客户端一键复制安装命令。
          </p>
          <div class="token-bar">
            <div class="flex-nowrap min-w-0 flex-1">
              <span class="token-bar-label">TOKEN</span>
              <code class="mono text-xs truncate">{{ payload.token }}</code>
            </div>
            <span class="token-bar-perm">{{ permSummary }}</span>
          </div>
        </section>

        <section class="panel panel-pad stack">
          <h2>2. 安装选项与客户端</h2>
          <div class="field">
            <label class="field-label" for="mcp-base-url">MCP 服务地址</label>
            <div class="flex-nowrap">
              <input
                id="mcp-base-url"
                v-model="baseUrl"
                type="url"
                class="mono flex-1 min-w-0"
                placeholder="https://elk-mcp.example.com"
              />
              <span class="muted mono text-xs shrink-0">/mcp</span>
            </div>
          </div>

          <NoticeBanner v-if="baseUrlCheck.warning" tone="warn">
            <span>{{ baseUrlCheck.warning }}</span>
          </NoticeBanner>

          <label
            class="check-label"
            :class="{ 'opacity-70': !payload.code }"
            :title="
              payload.code
                ? '同时配置 elk 与 gitnexus-remote 两个 MCP 端点'
                : '该成员未开启 code 权限，无法使用 gitnexus-remote'
            "
          >
            <input
              id="opt-gitnexus"
              v-model="includeGitnexus"
              type="checkbox"
              :disabled="!payload.code"
            />
            <span>
              同时安装 <code class="mono text-fg">gitnexus-remote</code>（源码调用链）
            </span>
          </label>

          <div class="field">
            <span class="field-label">密钥写入方式</span>
            <SegmentedControl v-model="tokenMode" :options="tokenModeOptions" compact />
          </div>

          <NoticeBanner v-if="tokenMode === 'inline'" tone="warn">
            <span>
              开箱即用模式：右侧命令直接内嵌明文 Token，复制即可使用，请通过私密渠道发给本人。
            </span>
          </NoticeBanner>
          <NoticeBanner v-else tone="success">
            <span>
              环境变量模式：配置文件不落明文密钥，需先在本机设置 <span class="mono">ELK_MCP_TOKEN</span>。
            </span>
          </NoticeBanner>

          <div class="field pt-2 border-t">
            <div class="row">
              <span class="field-label">选择 AI 客户端</span>
              <SegmentedControl v-model="os" :options="osOptions" compact />
            </div>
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
          </div>
        </section>
      </div>

      <!-- Right Column: Generated Commands & Verification -->
      <div class="stack">
        <div v-if="tokenMode === 'env'" class="mcp-step-box">
          <div class="row">
            <span class="font-medium text-fg text-sm">
              步骤 1：设置本机环境变量 <code class="mono">ELK_MCP_TOKEN</code>
            </span>
            <button
              type="button"
              class="btn btn-sm"
              @click="copyText(envSetupCmd, '环境变量命令')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制命令</span>
            </button>
          </div>
          <CodeViewer :content="envSetupCmd" />
        </div>

        <div v-if="selectedClient === 'ccswitch'" class="mcp-step-box">
          <div class="row">
            <span class="font-medium text-fg text-sm">同步启用到哪些应用：</span>
            <div class="flex gap-3">
              <label
                v-for="app in CCSWITCH_APPS"
                :key="app.id"
                class="check-label"
              >
                <input
                  type="checkbox"
                  :checked="ccsApps.includes(app.id)"
                  @change="toggleCcsApp(app.id, ($event.target as HTMLInputElement).checked)"
                />
                <span>{{ app.label }}</span>
              </label>
            </div>
          </div>
          <div class="flex gap-2">
            <button
              type="button"
              class="btn btn-primary btn-sm"
              @click="copyText(ccsLink, 'CC Switch 导入链接')"
            >
              <AppIcon name="copy" size="sm" />
              <span>一键复制 CC Switch 导入链接</span>
            </button>
            <a :href="ccsLink" rel="noopener" class="btn btn-sm mcp-link-btn">
              直接唤起本机 CC Switch
            </a>
          </div>
        </div>

        <div class="mcp-code-card">
          <div class="mcp-code-head">
            <div class="flex gap-2 min-w-0">
              <span class="font-semibold text-fg text-sm truncate">
                {{ clientPayload.primaryTitle }}
              </span>
              <StatusBadge tone="info">{{ clientPayload.primaryBadge }}</StatusBadge>
            </div>
            <button
              id="copy-primary-btn"
              type="button"
              class="btn btn-primary btn-sm shrink-0"
              @click="copyText(clientPayload.primaryCode, clientPayload.primaryTitle)"
            >
              <AppIcon name="copy" size="sm" />
              <span>一键复制</span>
            </button>
          </div>
          <CodeViewer :content="clientPayload.primaryCode" />
        </div>

        <details class="mcp-details" open>
          <summary class="mcp-details-summary">
            <span>{{ clientPayload.secondaryTitle }}</span>
            <span class="muted text-xs">折叠 / 展开</span>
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

        <div class="mcp-verify-box">
          {{ clientPayload.verify }}
        </div>

        <div v-if="!payload.applied && formattedTokensSnippet" class="panel panel-pad stack-sm">
          <div class="row">
            <h3>tokens.json 配置片段（仅含 SHA-256）</h3>
            <button
              type="button"
              class="btn btn-sm"
              @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制片段</span>
            </button>
          </div>
          <CodeViewer :content="formattedTokensSnippet" />
        </div>
      </div>
    </div>

    <div v-else-if="!payload.applied && formattedTokensSnippet" class="panel panel-pad stack-sm">
      <div class="row">
        <h3>tokens.json 配置片段（仅含 SHA-256）</h3>
        <button
          type="button"
          class="btn btn-sm"
          @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制片段</span>
        </button>
      </div>
      <CodeViewer :content="formattedTokensSnippet" />
    </div>
  </div>

  <!-- Legacy Drawer Mode Fallback -->
  <SlideDrawer
    v-else
    embedded
    :title="drawerTitle"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <!-- Status Header -->
    <div class="row">
      <div class="flex gap-2">
        <StatusBadge v-if="payload.applied" tone="success" dot>已生效</StatusBadge>
        <StatusBadge v-else tone="warning" dot>未自动写入</StatusBadge>
        <span class="mono font-semibold text-md">{{ payload.name }}</span>
      </div>
      <button
        v-if="payload.token"
        id="copy-raw-token-btn"
        type="button"
        class="btn btn-sm"
        @click="copyText(payload.token, '原始 Token')"
      >
        <AppIcon name="copy" size="sm" />
        <span>仅复制 Token</span>
      </button>
    </div>

    <NoticeBanner v-if="!payload.applied" tone="warn">
      <span>
        当前 <span class="mono">tokens.json</span> 未开启自动写入，成员
        <strong class="mono">{{ payload.name }}</strong> 的变更尚未生效。请手动将文末配置片段加入
        <span class="mono">tokens.json</span>。
      </span>
    </NoticeBanner>

    <!-- One-Click MCP Installer (shown when plaintext token was issued) -->
    <template v-if="payload.token">
      <p class="muted text-xs">
        请选择成员使用的 AI 客户端一键复制安装命令。
      </p>

      <!-- Compact Token Bar -->
      <div class="token-bar">
        <div class="flex-nowrap min-w-0 flex-1">
          <span class="token-bar-label">TOKEN</span>
          <code class="mono text-xs truncate">{{ payload.token }}</code>
        </div>
        <span class="token-bar-perm">{{ permSummary }}</span>
      </div>

      <!-- Global MCP Install Config Box -->
      <div class="mcp-config-box">
        <div class="mcp-url-row">
          <label class="field-label shrink-0" for="mcp-base-url">MCP 服务地址</label>
          <div class="flex-nowrap flex-1 min-w-0">
            <input
              id="mcp-base-url"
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

        <div class="row pt-2 border-t">
          <label
            class="check-label"
            :class="{ 'opacity-70': !payload.code }"
            :title="
              payload.code
                ? '同时配置 elk 与 gitnexus-remote 两个 MCP 端点'
                : '该成员未开启 code 权限，无法使用 gitnexus-remote'
            "
          >
            <input
              id="opt-gitnexus"
              v-model="includeGitnexus"
              type="checkbox"
              :disabled="!payload.code"
            />
            <span>
              同时安装 <code class="mono text-fg">gitnexus-remote</code>（源码调用链）
            </span>
          </label>

          <SegmentedControl
            v-model="tokenMode"
            :options="tokenModeOptions"
            compact
          />
        </div>

        <NoticeBanner v-if="tokenMode === 'inline'" tone="warn">
          <span>
            当前为开箱即用模式：下方安装命令与配置已直接内嵌明文 Token，复制即可使用，请通过私密渠道发给本人。
          </span>
        </NoticeBanner>
        <NoticeBanner v-else tone="success">
          <span>
            当前为环境变量模式：配置文件不落明文密钥，需先在本机设置 <span class="mono">ELK_MCP_TOKEN</span> 环境变量。
          </span>
        </NoticeBanner>
      </div>

      <!-- Client Selector + OS Switcher -->
      <div class="stack-sm">
        <div class="row">
          <span class="field-label">选择客户端</span>
          <SegmentedControl v-model="os" :options="osOptions" compact />
        </div>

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
      </div>

      <!-- Conditional Step 1: Env Variable Setup -->
      <div v-if="tokenMode === 'env'" class="mcp-step-box">
        <div class="row">
          <span class="font-medium text-fg text-sm">
            步骤 1：设置本机环境变量 <code class="mono">ELK_MCP_TOKEN</code>
          </span>
          <button
            type="button"
            class="btn btn-sm"
            @click="copyText(envSetupCmd, '环境变量命令')"
          >
            <AppIcon name="copy" size="sm" />
            <span>复制命令</span>
          </button>
        </div>
        <CodeViewer :content="envSetupCmd" />
      </div>

      <!-- Conditional CC Switch Options & Deep Link Actions -->
      <div v-if="selectedClient === 'ccswitch'" class="mcp-step-box">
        <div class="row">
          <span class="font-medium text-fg text-sm">同步启用到哪些应用：</span>
          <div class="flex gap-3">
            <label
              v-for="app in CCSWITCH_APPS"
              :key="app.id"
              class="check-label"
            >
              <input
                type="checkbox"
                :checked="ccsApps.includes(app.id)"
                @change="toggleCcsApp(app.id, ($event.target as HTMLInputElement).checked)"
              />
              <span>{{ app.label }}</span>
            </label>
          </div>
        </div>
        <div class="flex gap-2">
          <button
            type="button"
            class="btn btn-primary btn-sm"
            @click="copyText(ccsLink, 'CC Switch 导入链接')"
          >
            <AppIcon name="copy" size="sm" />
            <span>一键复制 CC Switch 导入链接</span>
          </button>
          <a
            :href="ccsLink"
            rel="noopener"
            class="btn btn-sm mcp-link-btn"
          >
            直接唤起本机 CC Switch
          </a>
        </div>
      </div>

      <!-- Primary One-Click Install Command Card -->
      <div class="mcp-code-card">
        <div class="mcp-code-head">
          <div class="flex gap-2 min-w-0">
            <span class="font-semibold text-fg text-sm truncate">
              {{ clientPayload.primaryTitle }}
            </span>
            <StatusBadge tone="info">{{ clientPayload.primaryBadge }}</StatusBadge>
          </div>
          <button
            id="copy-primary-btn"
            type="button"
            class="btn btn-primary btn-sm shrink-0"
            @click="copyText(clientPayload.primaryCode, clientPayload.primaryTitle)"
          >
            <AppIcon name="copy" size="sm" />
            <span>一键复制</span>
          </button>
        </div>
        <CodeViewer :content="clientPayload.primaryCode" />
      </div>

      <!-- Collapsible Secondary Manual Config Snippet -->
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

      <!-- Verification Hint -->
      <div class="mcp-verify-box">
        {{ clientPayload.verify }}
      </div>
    </template>

    <!-- Fallback tokens.json Snippet when read-only -->
    <div v-if="!payload.applied && formattedTokensSnippet" class="stack-sm">
      <div class="row">
        <h3>tokens.json 配置片段（仅含 SHA-256）</h3>
        <button
          type="button"
          class="btn btn-sm"
          @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制片段</span>
        </button>
      </div>
      <CodeViewer :content="formattedTokensSnippet" />
    </div>

    <template #footer>
      <span v-if="payload.token" class="muted text-xs mr-auto">
        关闭后自动隐藏明文
      </span>
      <button
        v-if="payload.token"
        id="copy-handoff-btn"
        type="button"
        class="btn btn-primary"
        @click="handleCopyHandoff"
      >
        <AppIcon name="copy" size="sm" />
        <span>复制完整指引（直接发给成员）</span>
      </button>
      <button
        v-else-if="!payload.applied && formattedTokensSnippet"
        type="button"
        class="btn btn-primary"
        @click="copyText(formattedTokensSnippet, ' tokens.json 片段')"
      >
        <AppIcon name="copy" size="sm" />
        <span>复制配置片段</span>
      </button>
      <button type="button" class="btn" @click="emit('close')">
        完成
      </button>
    </template>
  </SlideDrawer>
</template>
