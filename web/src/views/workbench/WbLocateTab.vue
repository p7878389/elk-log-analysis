<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatApiError, invokeAdminTool } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useToast } from '@/composables/useToast';
import type { CodeLocateToolResult, ElkEnvInfo } from '@/types/api';
import type { WorkbenchLocateHandoff } from '@/types/ui';

export interface LocateTabHandoff extends WorkbenchLocateHandoff {
  timestamp?: string;
}

const DEMO_STACK = [
  'com.example.order.BizException: 诊所关联订单缺失 detectId=DET2026120100891',
  '    at com.example.order.assembler.OrderAssembler.fillClinic(OrderAssembler.java:63)',
  '    at com.example.order.service.OrderSyncService.syncToClinic(OrderSyncService.java:184)',
  '    at com.example.order.controller.OrderCallbackController.handle(OrderCallbackController.java:91)',
  'Caused by: java.lang.NullPointerException: Cannot invoke "OrderDTO.getClinicId()" because "order" is null',
  '    at com.example.order.assembler.OrderAssembler.fillClinic(OrderAssembler.java:61)',
].join('\n');

const props = defineProps<{
  environments: ElkEnvInfo[];
  defaultEnv: string;
  env: string;
  envsLoaded: boolean;
  isProd: boolean;
  prodConfirmed: boolean;
  ensureProdConfirmed: (actionLabel?: string) => Promise<boolean>;
  handoff: LocateTabHandoff | null;
}>();

const emit = defineEmits<{
  (e: 'update:env', value: string): void;
  (e: 'handoff-consumed'): void;
}>();

const { user, writeEnabled } = useAuth();
const { openPrepareDrawer } = useDrawer();
const { showToast, copyText } = useToast();

const host = ref('');
const repo = ref('');
const branch = ref('');
const commit = ref('');
const timestamp = ref('');
const stack = ref('');

const loading = ref(false);
const locateError = ref<string | null>(null);
const result = ref<CodeLocateToolResult | null>(null);
const lastEnv = ref('');

const hasCodePermission = computed(() => Boolean(user.value?.code));

const hasContextBadges = computed(() =>
  Boolean(
    host.value.trim() ||
      repo.value.trim() ||
      branch.value.trim() ||
      commit.value.trim() ||
      timestamp.value.trim(),
  ),
);

const resultTargetLabel = computed(() => {
  if (!result.value?.repo) return '';
  if (result.value.branch) return `${result.value.repo}@${result.value.branch}`;
  return result.value.repo;
});

function envOptionLabel(item: ElkEnvInfo): string {
  const tags: string[] = [];
  if (item.name === props.defaultEnv) tags.push('默认');
  if (item.production) tags.push('生产');
  return tags.length ? `${item.name} (${tags.join(' · ')})` : item.name;
}

function onEnvChange(event: Event): void {
  const target = event.target as HTMLSelectElement;
  emit('update:env', target.value);
}

function fillDemoStack(): void {
  stack.value = DEMO_STACK;
  showToast('已填入示例异常堆栈');
}

function clearContext(): void {
  host.value = '';
  repo.value = '';
  branch.value = '';
  commit.value = '';
  timestamp.value = '';
}

function handleOpenPrepare(fromResult = false): void {
  if (fromResult && result.value) {
    openPrepareDrawer({
      repo: result.value.repo || repo.value.trim() || undefined,
      branch: result.value.branch || branch.value.trim() || undefined,
      commit: result.value.commit || commit.value.trim() || undefined,
      env: lastEnv.value || props.env || undefined,
    });
    return;
  }
  openPrepareDrawer({
    repo: repo.value.trim() || result.value?.repo || undefined,
    branch: branch.value.trim() || result.value?.branch || undefined,
    commit: commit.value.trim() || result.value?.commit || undefined,
    env: props.env || undefined,
  });
}

async function runLocate(): Promise<void> {
  if (!hasCodePermission.value) {
    showToast('当前账号缺少源码定位权限（code）', { tone: 'error' });
    return;
  }
  const trimmedStack = stack.value.trim();
  if (!trimmedStack) {
    showToast('请先输入异常堆栈', { tone: 'error' });
    return;
  }

  const ok = await props.ensureProdConfirmed('源码定位');
  if (!ok) return;

  // Strictly adhere to admin_workbench.py LOCATE whitelist:
  // {"env","host","service","repo","module","stack","context","max_snippets","confirm_production"}
  const args: Record<string, unknown> = {
    stack: trimmedStack,
  };
  if (props.env) args.env = props.env;
  if (host.value.trim()) args.host = host.value.trim();
  if (repo.value.trim()) args.repo = repo.value.trim();
  if (props.isProd) args.confirm_production = true;

  loading.value = true;
  locateError.value = null;

  try {
    const res = await invokeAdminTool<CodeLocateToolResult>('code_locate', args);
    result.value = res;
    lastEnv.value = props.env || props.defaultEnv;
    if (res.repo && !repo.value.trim()) repo.value = res.repo;
    if (res.branch && !branch.value.trim()) branch.value = res.branch;
    if (res.commit && !commit.value.trim()) commit.value = res.commit;
    showToast('已完成堆栈源码定位');
  } catch (err) {
    const msg = formatApiError(err, '堆栈源码定位失败');
    locateError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    loading.value = false;
  }
}

const autoRunPending = ref(false);

watch(
  () => props.handoff,
  (incoming) => {
    if (!incoming) return;
    if (incoming.host !== undefined) host.value = incoming.host;
    if (incoming.repo !== undefined) repo.value = incoming.repo;
    if (incoming.stack !== undefined) stack.value = incoming.stack;
    if (incoming.timestamp !== undefined) timestamp.value = incoming.timestamp;
    emit('handoff-consumed');
    autoRunPending.value = Boolean(incoming.stack && incoming.stack.trim());
  },
  { immediate: true },
);

watch(
  [autoRunPending, () => props.envsLoaded],
  ([shouldRun, loaded]) => {
    if (!shouldRun || !loaded) return;
    autoRunPending.value = false;
    if (!stack.value.trim() || !hasCodePermission.value) return;
    const likelyProd =
      props.isProd ||
      (props.environments.length === 0 && props.env.toLowerCase().includes('prod'));
    if (!likelyProd || props.prodConfirmed) {
      void runLocate();
    } else {
      showToast('已带入生产环境堆栈，请确认生产查询后点击「定位源码」');
    }
  },
  { immediate: true },
);
</script>

<template>
  <div class="grid-split">
    <section class="panel panel-pad stack">
      <div class="row">
        <h2>输入异常堆栈</h2>
        <select
          aria-label="ELK 环境"
          :value="env"
          :disabled="environments.length === 0"
          @change="onEnvChange"
        >
          <option v-if="environments.length === 0" value="">加载环境中...</option>
          <option v-for="item in environments" :key="item.name" :value="item.name">
            {{ envOptionLabel(item) }}
          </option>
        </select>
      </div>

      <NoticeBanner v-if="!hasCodePermission" tone="warn">
        当前账号未开通源码权限（code），无法执行源码定位或准备工作树索引。
      </NoticeBanner>

      <div v-if="hasContextBadges" class="flex gap-1-5">
        <StatusBadge v-if="host.trim()" mono>host: {{ host.trim() }}</StatusBadge>
        <StatusBadge v-if="repo.trim()" mono>repo: {{ repo.trim() }}</StatusBadge>
        <StatusBadge v-if="branch.trim()" mono>branch: {{ branch.trim() }}</StatusBadge>
        <StatusBadge v-if="commit.trim()" mono>
          commit: {{ commit.trim().slice(0, 10) }}
        </StatusBadge>
        <StatusBadge v-if="timestamp.trim()" mono>time: {{ timestamp.trim() }}</StatusBadge>
        <button type="button" class="btn-link text-xs" @click="clearContext">清空上下文</button>
      </div>

      <div class="grid-2">
        <div class="field">
          <label class="field-label" for="wb-locate-host">Host / Pod（可选）</label>
          <input
            id="wb-locate-host"
            v-model="host"
            type="text"
            class="mono"
            placeholder="如 order-gateway-6f8b9c-x9k2p"
          />
        </div>
        <div class="field">
          <label class="field-label" for="wb-locate-repo">仓库名 repo（可选）</label>
          <input
            id="wb-locate-repo"
            v-model="repo"
            type="text"
            class="mono"
            placeholder="留空由堆栈与映射自动推断"
          />
        </div>
      </div>

      <div class="grid-3">
        <div class="field">
          <label class="field-label" for="wb-locate-branch">分支（准备工作树用）</label>
          <input
            id="wb-locate-branch"
            v-model="branch"
            type="text"
            class="mono"
            placeholder="如 beta / master"
          />
        </div>
        <div class="field">
          <label class="field-label" for="wb-locate-commit">Commit（准备工作树用）</label>
          <input
            id="wb-locate-commit"
            v-model="commit"
            type="text"
            class="mono"
            placeholder="可选 commit hash"
          />
        </div>
        <div class="field">
          <label class="field-label" for="wb-locate-ts">日志时间（参考）</label>
          <input
            id="wb-locate-ts"
            v-model="timestamp"
            type="text"
            class="mono"
            placeholder="自动从日志行带入"
          />
        </div>
      </div>

      <div class="field">
        <label class="field-label" for="wb-locate-stack">异常堆栈</label>
        <textarea
          id="wb-locate-stack"
          v-model="stack"
          rows="10"
          class="mono"
          placeholder="从「搜日志 / 查链路」一键带入，或直接粘贴 Java / Python / Go 异常堆栈..."
        />
      </div>

      <div class="row">
        <button type="button" class="btn-link" @click="fillDemoStack">
          填入示例堆栈
        </button>
        <div class="flex">
          <button
            type="button"
            class="btn"
            :disabled="!hasCodePermission"
            @click="handleOpenPrepare(false)"
          >
            准备工作树与索引
          </button>
          <button
            type="button"
            class="btn btn-primary"
            :disabled="loading || !hasCodePermission || !env"
            @click="runLocate"
          >
            {{ loading ? '定位中...' : '定位源码' }}
          </button>
        </div>
      </div>
    </section>

    <section class="panel panel-pad stack">
      <NoticeBanner v-if="locateError" tone="error">
        {{ locateError }}
      </NoticeBanner>

      <div v-if="loading" class="empty-state wb-locate-empty">
        正在按环境部署版本对齐并定位堆栈源码...
      </div>

      <template v-else-if="result">
        <div class="row">
          <div class="flex">
            <h2>根因定位结果</h2>
            <StatusBadge v-if="resultTargetLabel" tone="success" dot mono>
              {{ resultTargetLabel }}
            </StatusBadge>
          </div>

          <div class="flex">
            <button
              type="button"
              class="btn btn-sm"
              :disabled="!hasCodePermission || !writeEnabled"
              :title="!writeEnabled ? '当前控制台为只读模式' : undefined"
              @click="handleOpenPrepare(true)"
            >
              为此提交准备索引
            </button>
            <button
              type="button"
              class="btn btn-sm btn-ghost"
              @click="copyText(result.text, '源码定位结果')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制</span>
            </button>
          </div>
        </div>

        <div class="flex gap-1-5">
          <StatusBadge v-if="result.commit" mono :title="result.commit">
            commit: {{ result.commit.slice(0, 10) }}
          </StatusBadge>
          <StatusBadge v-if="result.module" mono>
            module: {{ result.module }}
          </StatusBadge>
          <StatusBadge v-if="result.alignment" tone="info">
            对齐方式: {{ result.alignment }}
          </StatusBadge>
        </div>

        <CodeViewer :content="result.text" wrap tall />
      </template>

      <div v-else class="empty-state wb-locate-empty stack-sm">
        <p class="font-medium text-fg">等待异常堆栈输入</p>
        <p class="muted text-sm">
          在左侧粘贴异常堆栈，或从「搜日志 / 查链路」结果中一键带入，系统将按对应环境分支与部署提交定位源码片段。
        </p>
      </div>
    </section>
  </div>
</template>

<style scoped>
.wb-locate-empty {
  margin: auto;
  padding: 48px 16px;
}
</style>
