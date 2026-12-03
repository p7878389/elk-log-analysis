<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { formatApiError, invokeAdminTool } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type { ElkEnvInfo, ElkEnvsToolResult } from '@/types/api';
import type {
  SegmentedOption,
  WorkbenchMode,
  WorkbenchTraceHandoff,
} from '@/types/ui';
import WbAdvTab from './WbAdvTab.vue';
import WbLocateTab, { type LocateTabHandoff } from './WbLocateTab.vue';
import WbSearchTab from './WbSearchTab.vue';
import WbTraceTab from './WbTraceTab.vue';

const { user } = useAuth();
const { confirm } = useConfirm();
const { showToast } = useToast();
const {
  workbenchMode,
  fromAudit,
  traceHandoff,
  locateHandoff,
  navigate,
  setWorkbenchMode,
  clearTraceHandoff,
  clearLocateHandoff,
  returnToAudit,
} = useNav();

const MODE_OPTIONS: SegmentedOption<WorkbenchMode>[] = [
  { value: 'search', label: '搜日志' },
  { value: 'trace', label: '查链路' },
  { value: 'locate', label: '定位源码' },
  { value: 'adv', label: '高级工具' },
];

const environments = ref<ElkEnvInfo[]>([]);
const defaultEnv = ref('');
const selectedEnv = ref('');
const prodConfirmed = ref(false);
const envsLoading = ref(false);
const envsLoaded = ref(false);
const envsError = ref<string | null>(null);

const pendingTrace = ref<WorkbenchTraceHandoff | null>(null);
const pendingLocate = ref<LocateTabHandoff | null>(null);

const selectedEnvInfo = computed<ElkEnvInfo | null>(
  () => environments.value.find((item) => item.name === selectedEnv.value) ?? null,
);

const isProd = computed(() => Boolean(selectedEnvInfo.value?.production));
const hasProdPermission = computed(() => Boolean(user.value?.prod));

function pickDefaultNonProdEnv(list: ElkEnvInfo[], serverDefault: string): string {
  const def = list.find((item) => item.name === serverDefault);
  if (def && !def.production) return def.name;
  const firstNonProd = list.find((item) => !item.production);
  if (firstNonProd) return firstNonProd.name;
  return def?.name || list[0]?.name || serverDefault || '';
}

function updateSelectedEnv(nextEnv: string): void {
  if (nextEnv === selectedEnv.value) return;
  selectedEnv.value = nextEnv;
  prodConfirmed.value = false;
}

async function ensureProdConfirmed(actionLabel = '查询'): Promise<boolean> {
  if (!isProd.value) return true;
  if (!hasProdPermission.value) {
    showToast('当前账号未开通生产环境（prod）权限，请联系管理员授权', {
      tone: 'error',
    });
    return false;
  }
  if (prodConfirmed.value) return true;

  const accepted = await confirm({
    title: '确认查询生产环境',
    desc: `当前选中的环境为生产环境（${selectedEnv.value}），即将执行「${actionLabel}」。生产查询将强制启用字段脱敏与慢查询护栏，并记入调用审计。`,
    confirmText: '确认并执行',
    cancelText: '取消',
    danger: true,
    note: '将携带 confirm_production=true 发起本次只读查询。',
  });
  if (accepted) {
    prodConfirmed.value = true;
  }
  return accepted;
}

async function loadEnvironments(): Promise<void> {
  envsLoading.value = true;
  envsError.value = null;
  try {
    const res = await invokeAdminTool<ElkEnvsToolResult>('elk_envs', {});
    environments.value = res.environments ?? [];
    defaultEnv.value = res.default ?? '';
    if (!selectedEnv.value) {
      selectedEnv.value = pickDefaultNonProdEnv(environments.value, defaultEnv.value);
    } else if (
      environments.value.length > 0 &&
      !environments.value.some((item) => item.name === selectedEnv.value)
    ) {
      selectedEnv.value = pickDefaultNonProdEnv(environments.value, defaultEnv.value);
      prodConfirmed.value = false;
    }
  } catch (err) {
    envsError.value = formatApiError(err, '加载 ELK 环境列表失败');
  } finally {
    envsLoading.value = false;
    envsLoaded.value = true;
  }
}

function handleInternalJumpTrace(payload: { traceId: string; env: string }): void {
  if (payload.env) {
    updateSelectedEnv(payload.env);
  }
  setWorkbenchMode('trace');
  pendingTrace.value = {
    traceId: payload.traceId,
    env: payload.env,
  };
}

function handleInternalJumpLocate(payload: {
  env: string;
  host?: string;
  stack: string;
  timestamp?: string;
}): void {
  if (payload.env) {
    updateSelectedEnv(payload.env);
  }
  setWorkbenchMode('locate');
  pendingLocate.value = {
    env: payload.env,
    host: payload.host,
    stack: payload.stack,
    timestamp: payload.timestamp,
  };
}

watch(
  traceHandoff,
  (incoming) => {
    if (!incoming) return;
    if (incoming.env) {
      updateSelectedEnv(incoming.env);
    }
    setWorkbenchMode('trace');
    pendingTrace.value = { ...incoming };
    clearTraceHandoff();
  },
  { immediate: true },
);

watch(
  locateHandoff,
  (incoming) => {
    if (!incoming) return;
    if (incoming.env) {
      updateSelectedEnv(incoming.env);
    }
    setWorkbenchMode('locate');
    pendingLocate.value = { ...incoming };
    clearLocateHandoff();
  },
  { immediate: true },
);

onMounted(() => {
  void loadEnvironments();
});
</script>

<template>
  <div class="stack-lg">
    <div class="row">
      <div class="flex">
        <SegmentedControl
          :model-value="workbenchMode"
          :options="MODE_OPTIONS"
          @update:model-value="setWorkbenchMode"
        />
        <button
          v-if="fromAudit"
          type="button"
          class="btn btn-sm"
          @click="returnToAudit()"
        >
          ← 返回调用审计
        </button>
      </div>
      <span class="muted text-sm">继承生产保护、字段脱敏与慢查询护栏</span>
    </div>

    <NoticeBanner v-if="envsError" tone="error">
      <span>{{ envsError }}</span>
      <template #actions>
        <button
          type="button"
          class="btn btn-sm"
          :disabled="envsLoading"
          @click="loadEnvironments"
        >
          重试
        </button>
      </template>
    </NoticeBanner>

    <NoticeBanner v-else-if="envsLoaded && environments.length === 0" tone="warn">
      <span>当前尚未配置任何 ELK 环境，暂时无法执行日志检索、链路追踪或堆栈定位。</span>
      <template #actions>
        <button
          type="button"
          class="btn btn-sm"
          @click="navigate('system', { systemTab: 'envs' })"
        >
          前往配置 ELK 环境 →
        </button>
      </template>
    </NoticeBanner>

    <NoticeBanner v-if="isProd" tone="error">
      <span>
        <strong>生产环境（{{ selectedEnv }}）</strong>
        · 已启用自动脱敏与慢查询护栏，查询前须二次确认
        <template v-if="!hasProdPermission">
          · 当前账号缺少 prod 查询权限，服务端将拒绝生产查询
        </template>
      </span>
      <template #actions>
        <label v-if="hasProdPermission" class="check-label wb-prod-check">
          <input v-model="prodConfirmed" type="checkbox" />
          <span>我确认本次查询生产环境</span>
        </label>
        <StatusBadge v-else tone="error">无 prod 权限</StatusBadge>
      </template>
    </NoticeBanner>

    <WbSearchTab
      v-show="workbenchMode === 'search'"
      :environments="environments"
      :default-env="defaultEnv"
      :env="selectedEnv"
      :is-prod="isProd"
      :prod-confirmed="prodConfirmed"
      :ensure-prod-confirmed="ensureProdConfirmed"
      @update:env="updateSelectedEnv"
      @jump-trace="handleInternalJumpTrace"
      @jump-locate="handleInternalJumpLocate"
    />

    <WbTraceTab
      v-show="workbenchMode === 'trace'"
      :environments="environments"
      :default-env="defaultEnv"
      :env="selectedEnv"
      :envs-loaded="envsLoaded"
      :is-prod="isProd"
      :prod-confirmed="prodConfirmed"
      :ensure-prod-confirmed="ensureProdConfirmed"
      :handoff="pendingTrace"
      @update:env="updateSelectedEnv"
      @jump-locate="handleInternalJumpLocate"
      @handoff-consumed="pendingTrace = null"
    />

    <WbLocateTab
      v-show="workbenchMode === 'locate'"
      :environments="environments"
      :default-env="defaultEnv"
      :env="selectedEnv"
      :envs-loaded="envsLoaded"
      :is-prod="isProd"
      :prod-confirmed="prodConfirmed"
      :ensure-prod-confirmed="ensureProdConfirmed"
      :handoff="pendingLocate"
      @update:env="updateSelectedEnv"
      @handoff-consumed="pendingLocate = null"
    />

    <WbAdvTab
      v-show="workbenchMode === 'adv'"
      :environments="environments"
      :default-env="defaultEnv"
      :env="selectedEnv"
      :is-prod="isProd"
      :prod-confirmed="prodConfirmed"
      :ensure-prod-confirmed="ensureProdConfirmed"
      :active="workbenchMode === 'adv'"
      @update:env="updateSelectedEnv"
    />
  </div>
</template>

<style scoped>
.wb-prod-check {
  color: var(--error);
  font-weight: 500;
}
</style>
