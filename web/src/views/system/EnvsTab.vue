<script setup lang="ts">
import { computed, onMounted, reactive, ref, watch } from 'vue';
import {
  deleteElkEnv,
  formatApiError,
  getElkEnvsConfig,
  getOverview,
  invokeAdminTool,
  updateElkEnv,
} from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useToast } from '@/composables/useToast';
import type {
  ElkConnectivityItem,
  ElkEnvConfigItem,
  ElkEnvsConfigResponse,
  OverviewElkConnectivityData,
  TextToolResult,
} from '@/types/api';
import type { KeyValueItem, StatusTone } from '@/types/ui';

interface PingOverride {
  status: 'ok' | 'error';
  ms: number;
  detail: string;
  output: string;
}

interface EnvCardItem {
  name: string;
  config: ElkEnvConfigItem;
  aliases: string[];
  production: boolean;
  disabled: boolean;
  isDefault: boolean;
  editable: boolean;
  status: 'ok' | 'error' | 'protected_unprobed' | 'unprobed' | 'disabled';
  ms: number | null;
  detail: string;
  output: string | null;
}

const props = withDefaults(
  defineProps<{
    refreshKey?: number;
  }>(),
  {
    refreshKey: 0,
  },
);

const emit = defineEmits<{
  (e: 'update:count', count: number): void;
  (e: 'update:writable', writable: boolean, hint: string): void;
}>();

const { user, writeEnabled, writeHint } = useAuth();
const { confirm } = useConfirm();
const { openEnvFormDrawer } = useDrawer();
const { showToast } = useToast();
const { formatDateTime, formatDurationMs } = useFormat();

const loading = ref(false);
const error = ref<string | null>(null);
const configInfo = ref<ElkEnvsConfigResponse | null>(null);
const connectivityData = ref<OverviewElkConnectivityData | null>(null);
const collectedAt = ref<number | null>(null);

const busyEnv = ref<string | null>(null);
const pingingEnv = ref<string | null>(null);
const pingOverrides = reactive<Record<string, PingOverride>>({});

const canEditAny = computed(
  () => Boolean(writeEnabled.value && configInfo.value?.writable),
);

const cards = computed<EnvCardItem[]>(() => {
  const connMap = new Map<string, ElkConnectivityItem>();
  for (const item of connectivityData.value?.items ?? []) {
    connMap.set(item.env, item);
  }
  const defaultEnv = configInfo.value?.default_env || connectivityData.value?.default_env || '';

  return (configInfo.value?.items ?? []).map((item) => {
    const conn = connMap.get(item.name);
    const over = pingOverrides[item.name];
    const isDef = item.is_default || item.name === defaultEnv || Boolean(conn?.default);
    const status: EnvCardItem['status'] = item.disabled
      ? 'disabled'
      : over?.status ??
        conn?.status ??
        (item.production ? 'protected_unprobed' : 'unprobed');
    const detail = item.disabled
      ? '环境已禁用，不参与探活与查询'
      : over?.detail ??
        conn?.detail ??
        (item.production ? '生产环境默认不自动探测' : '尚未探测');
    return {
      name: item.name,
      config: item,
      aliases: item.aliases ?? [],
      production: item.production,
      disabled: item.disabled,
      isDefault: isDef,
      editable: item.editable,
      status,
      ms: item.disabled ? null : over?.ms ?? conn?.ms ?? null,
      detail,
      output: item.disabled ? null : over?.output ?? null,
    };
  });
});

function statusDotTone(status: EnvCardItem['status']): StatusTone {
  if (status === 'ok') return 'success';
  if (status === 'error') return 'error';
  if (status === 'protected_unprobed') return 'warning';
  return 'muted';
}

function statusText(status: EnvCardItem['status']): string {
  if (status === 'disabled') return '已禁用';
  if (status === 'ok') return '连通正常';
  if (status === 'error') return '探测异常';
  if (status === 'protected_unprobed') return '生产保护（未自动探测）';
  return '尚未探测';
}

function authSummary(cfg: ElkEnvConfigItem): string {
  if (cfg.auth_type === 'basic') {
    const suffix = cfg.has_secret
      ? cfg.secret_kind === 'inline'
        ? '已配置密码'
        : cfg.secret_ref || cfg.secret_kind
      : '未设密码';
    return `Basic · ${cfg.username || '—'} (${suffix})`;
  }
  if (cfg.auth_type === 'apikey') {
    const suffix = cfg.has_secret
      ? cfg.secret_kind === 'inline'
        ? '已配置'
        : cfg.secret_ref || cfg.secret_kind
      : '未配置';
    return `ApiKey (${suffix})`;
  }
  return '无认证';
}

function buildKvItems(card: EnvCardItem): KeyValueItem[] {
  const c = card.config;
  return [
    {
      label: '服务地址',
      value: c.url || '—',
      mono: true,
    },
    {
      label: '模式 / 索引',
      value: `${c.mode} · ${c.index || '*'}`,
      mono: true,
    },
    {
      label: '环境别名',
      value: card.aliases.length > 0 ? card.aliases.join(', ') : '—',
      mono: true,
    },
    {
      label: '认证方式',
      value: authSummary(c),
      mono: true,
    },
    {
      label: '连通状态',
      value:
        card.ms !== null
          ? `${statusText(card.status)} (${formatDurationMs(card.ms)})`
          : statusText(card.status),
    },
    {
      label: '状态详情',
      value: card.detail || '—',
    },
  ];
}

function canMutateCard(card: EnvCardItem): boolean {
  if (!writeEnabled.value || !card.editable) return false;
  if (card.production && !user.value?.prod) return false;
  return true;
}

function mutateDisabledReason(card: EnvCardItem): string | undefined {
  if (!writeEnabled.value) return writeHint.value || '当前为只读模式';
  if (!card.editable) return configInfo.value?.reason || '当前配置来源为只读';
  if (card.production && !user.value?.prod) return '当前账号无 prod 权限，无法修改生产环境';
  return undefined;
}

async function fetchEnvs(forceRefresh = false): Promise<void> {
  loading.value = true;
  error.value = null;
  const [cfgRes, overviewRes] = await Promise.allSettled([
    getElkEnvsConfig(),
    getOverview(forceRefresh),
  ]);

  const errors: string[] = [];

  if (cfgRes.status === 'fulfilled') {
    configInfo.value = cfgRes.value;
    emit('update:writable', cfgRes.value.writable, cfgRes.value.reason || '');
  } else {
    errors.push(formatApiError(cfgRes.reason, '获取 ELK 环境配置失败'));
    emit('update:writable', false, '');
  }

  if (overviewRes.status === 'fulfilled') {
    const snap = overviewRes.value.snapshots?.elk_connectivity;
    connectivityData.value = snap?.data ?? null;
    collectedAt.value = snap?.collected_at ?? null;
  } else {
    errors.push(formatApiError(overviewRes.reason, '获取连通性快照失败'));
  }

  if (errors.length === 2 || (errors.length === 1 && cards.value.length === 0)) {
    error.value = errors.join('；');
  }

  emit('update:count', cards.value.length);
  loading.value = false;
}

function handleCreate(): void {
  if (!canEditAny.value) return;
  openEnvFormDrawer(null, () => {
    void fetchEnvs(true);
  });
}

function handleEdit(card: EnvCardItem): void {
  if (!canMutateCard(card) || busyEnv.value) return;
  openEnvFormDrawer(card.config, () => {
    delete pingOverrides[card.name];
    void fetchEnvs(true);
  });
}

async function handleToggleDisabled(card: EnvCardItem): Promise<void> {
  if (!canMutateCard(card) || busyEnv.value) return;
  const nextDisabled = !card.disabled;
  if (nextDisabled) {
    const confirmed = await confirm({
      title: `禁用 ELK 环境 (${card.name})`,
      desc: `禁用后 ${card.name} 将不再参与后台探活，MCP 工具与工作台也将拒绝查询该环境。${
        card.isDefault ? '该环境当前为默认环境，禁用期间查询将自动回退到其他启用环境。' : ''
      }`,
      confirmText: '确认禁用',
      danger: true,
    });
    if (!confirmed) return;
  }

  busyEnv.value = card.name;
  try {
    await updateElkEnv(card.name, { disabled: nextDisabled });
    delete pingOverrides[card.name];
    showToast(nextDisabled ? `已禁用 ELK 环境 ${card.name}` : `已启用 ELK 环境 ${card.name}`);
    await fetchEnvs(true);
  } catch (err) {
    showToast(formatApiError(err, `${nextDisabled ? '禁用' : '启用'} ${card.name} 失败`), {
      tone: 'error',
    });
  } finally {
    busyEnv.value = null;
  }
}

async function handleDelete(card: EnvCardItem): Promise<void> {
  if (!canMutateCard(card) || busyEnv.value) return;
  const confirmed = await confirm({
    title: `删除 ELK 环境 (${card.name})`,
    desc: `确定删除 ELK 环境 ${card.name}？删除后将立即从配置中移除并写入管理变更审计，无法恢复。`,
    confirmText: '确认删除',
    danger: true,
    note: card.isDefault ? '该环境当前为默认环境，删除后将自动切换至其他可用环境。' : undefined,
  });
  if (!confirmed) return;

  busyEnv.value = card.name;
  try {
    await deleteElkEnv(card.name);
    delete pingOverrides[card.name];
    showToast(`已删除 ELK 环境 ${card.name}`);
    await fetchEnvs(true);
  } catch (err) {
    showToast(formatApiError(err, `删除 ${card.name} 失败`), { tone: 'error' });
  } finally {
    busyEnv.value = null;
  }
}

async function handlePing(card: EnvCardItem): Promise<void> {
  if (card.disabled) return;
  if (card.production) {
    if (!user.value?.prod) {
      showToast('当前管理员无 prod 权限，无法探测生产环境', { tone: 'error' });
      return;
    }
    const confirmed = await confirm({
      title: `确认探测生产环境 (${card.name})`,
      desc: `生产环境默认永不自动探活，是否立即对 ${card.name} 执行一次只读 elk_ping？本次操作会记入调用审计。`,
      confirmText: '确认探测',
      danger: true,
    });
    if (!confirmed) return;
  }

  pingingEnv.value = card.name;
  const started = performance.now();
  try {
    const args: Record<string, unknown> = { env: card.name };
    if (card.production) {
      args.confirm_production = true;
    }
    const res = await invokeAdminTool<TextToolResult>('elk_ping', args);
    const ms = Math.max(1, Math.round(performance.now() - started));
    const text = (res.text ?? '').trim();
    const firstLine = text.split('\n').find((l) => l.trim()) ?? '连通正常';
    pingOverrides[card.name] = {
      status: 'ok',
      ms,
      detail: firstLine,
      output: text,
    };
    showToast(`elk_ping ${card.name} 探测完成 (${ms}ms)`);
  } catch (err) {
    const ms = Math.max(1, Math.round(performance.now() - started));
    const msg = formatApiError(err, `elk_ping ${card.name} 探测失败`);
    pingOverrides[card.name] = {
      status: 'error',
      ms,
      detail: msg,
      output: msg,
    };
    showToast(msg, { tone: 'error' });
  } finally {
    pingingEnv.value = null;
  }
}

watch(
  () => props.refreshKey,
  () => {
    void fetchEnvs(true);
  },
);

onMounted(() => {
  void fetchEnvs(false);
});
</script>

<template>
  <div class="stack">
    <NoticeBanner v-if="configInfo?.writable">
      <span>
        配置来源：<strong class="mono">{{ configInfo.path || configInfo.source_label }}</strong>（原子写入 · 热生效，支持新增、编辑、禁用与删除）
      </span>
    </NoticeBanner>

    <NoticeBanner v-else-if="configInfo" tone="warn">
      <span>
        只读模式（{{ configInfo.source_label }}）：{{ configInfo.reason || '当前来源不支持页面编辑 ELK 环境' }}
      </span>
    </NoticeBanner>

    <div class="row">
      <span class="muted text-sm">
        非生产启用环境通过后台快照自动巡检，生产环境严格遵循按需手动确认探测原则
        <template v-if="collectedAt">
          · 快照时间 <span class="mono num">{{ formatDateTime(collectedAt) }}</span>
        </template>
      </span>
      <button
        type="button"
        class="btn btn-sm"
        :disabled="loading"
        @click="fetchEnvs(true)"
      >
        <AppIcon name="refresh" size="sm" />
        <span>{{ loading ? '刷新中…' : '刷新状态' }}</span>
      </button>
    </div>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="fetchEnvs(true)">重试</button>
      </template>
    </NoticeBanner>

    <div v-if="loading && cards.length === 0" class="panel empty-state">
      正在加载 ELK 环境配置…
    </div>

    <div v-else-if="cards.length === 0" class="panel empty-state stack-sm">
      <div>未发现已配置的 ELK 环境</div>
      <button
        v-if="canEditAny"
        type="button"
        class="btn btn-primary btn-sm"
        @click="handleCreate"
      >
        <AppIcon name="plus" size="sm" />
        <span>新增第一个 ELK 环境</span>
      </button>
    </div>

    <div v-else class="grid-3">
      <section
        v-for="card in cards"
        :key="card.name"
        class="panel panel-pad stack env-card"
        :class="{ 'env-card-disabled': card.disabled }"
      >
        <div class="row">
          <div class="flex gap-1-5 min-w-0">
            <StatusDot :tone="statusDotTone(card.status)" />
            <strong class="mono text-lg truncate">{{ card.name }}</strong>
            <StatusBadge v-if="card.isDefault" tone="info">默认</StatusBadge>
            <StatusBadge v-if="card.disabled" tone="muted">已禁用</StatusBadge>
          </div>
          <div class="flex gap-1 shrink-0">
            <StatusBadge v-if="card.production" tone="error">PROD</StatusBadge>
            <StatusBadge v-else>非生产</StatusBadge>
          </div>
        </div>

        <KeyValueGrid :items="buildKvItems(card)" />

        <CodeViewer
          v-if="card.output"
          :content="card.output"
          wrap
        />

        <div class="row pt-2-5 border-t mt-auto">
          <button
            type="button"
            class="btn btn-sm shrink-0"
            :disabled="
              card.disabled ||
                !writeEnabled ||
                pingingEnv === card.name ||
                busyEnv === card.name ||
                (card.production && !user?.prod)
            "
            :title="
              card.disabled
                ? '环境已禁用'
                : !writeEnabled
                  ? '当前为只读模式'
                  : card.production && !user?.prod
                    ? '当前账号无 prod 权限'
                    : `对 ${card.name} 执行 elk_ping`
            "
            @click="handlePing(card)"
          >
            {{ pingingEnv === card.name ? '探测中…' : 'Ping 探测' }}
          </button>

          <div v-if="card.editable" class="flex gap-2-5 shrink-0">
            <button
              type="button"
              class="btn-link"
              :disabled="!canMutateCard(card) || busyEnv === card.name"
              :title="mutateDisabledReason(card)"
              @click="handleEdit(card)"
            >
              编辑
            </button>
            <button
              type="button"
              class="btn-link"
              :disabled="!canMutateCard(card) || busyEnv === card.name"
              :title="mutateDisabledReason(card)"
              @click="handleToggleDisabled(card)"
            >
              {{ card.disabled ? '启用' : '禁用' }}
            </button>
            <button
              type="button"
              class="btn-link btn-link-danger"
              :disabled="!canMutateCard(card) || busyEnv === card.name"
              :title="mutateDisabledReason(card)"
              @click="handleDelete(card)"
            >
              删除
            </button>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.env-card {
  height: 100%;
}

.env-card-disabled {
  opacity: 0.78;
}
</style>
