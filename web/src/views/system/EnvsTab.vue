<script setup lang="ts">
import { computed, onMounted, reactive, ref } from 'vue';
import { formatApiError, getOverview, invokeAdminTool } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useFormat } from '@/composables/useFormat';
import { useToast } from '@/composables/useToast';
import type {
  ElkConnectivityItem,
  ElkEnvInfo,
  ElkEnvsToolResult,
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
  aliases: string[];
  production: boolean;
  isDefault: boolean;
  status: 'ok' | 'error' | 'protected_unprobed' | 'unprobed';
  ms: number | null;
  detail: string;
  output: string | null;
}

const emit = defineEmits<{
  (e: 'update:count', count: number): void;
}>();

const { user, writeEnabled } = useAuth();
const { confirm } = useConfirm();
const { showToast } = useToast();
const { formatDateTime, formatDurationMs } = useFormat();

const loading = ref(false);
const error = ref<string | null>(null);
const envsMeta = ref<ElkEnvInfo[]>([]);
const defaultEnv = ref('');
const connectivityData = ref<OverviewElkConnectivityData | null>(null);
const collectedAt = ref<number | null>(null);

const pingingEnv = ref<string | null>(null);
const pingOverrides = reactive<Record<string, PingOverride>>({});

const cards = computed<EnvCardItem[]>(() => {
  const connMap = new Map<string, ElkConnectivityItem>();
  for (const item of connectivityData.value?.items ?? []) {
    connMap.set(item.env, item);
  }

  const seen = new Set<string>();
  const result: EnvCardItem[] = [];

  for (const info of envsMeta.value) {
    seen.add(info.name);
    const conn = connMap.get(info.name);
    const over = pingOverrides[info.name];
    const isDef = info.name === defaultEnv.value || Boolean(conn?.default);
    result.push({
      name: info.name,
      aliases: info.aliases ?? [],
      production: info.production,
      isDefault: isDef,
      status: over?.status ?? conn?.status ?? (info.production ? 'protected_unprobed' : 'unprobed'),
      ms: over?.ms ?? conn?.ms ?? null,
      detail: over?.detail ?? conn?.detail ?? (info.production ? '生产环境默认不自动探测' : '尚未探测'),
      output: over?.output ?? null,
    });
  }

  for (const conn of connectivityData.value?.items ?? []) {
    if (seen.has(conn.env)) continue;
    const over = pingOverrides[conn.env];
    result.push({
      name: conn.env,
      aliases: [],
      production: conn.production,
      isDefault: conn.default || conn.env === defaultEnv.value,
      status: over?.status ?? conn.status,
      ms: over?.ms ?? conn.ms ?? null,
      detail: over?.detail ?? conn.detail,
      output: over?.output ?? null,
    });
  }

  return result;
});

function statusDotTone(status: EnvCardItem['status']): StatusTone {
  if (status === 'ok') return 'success';
  if (status === 'error') return 'error';
  if (status === 'protected_unprobed') return 'warning';
  return 'muted';
}

function statusText(status: EnvCardItem['status']): string {
  if (status === 'ok') return '连通正常';
  if (status === 'error') return '探测异常';
  if (status === 'protected_unprobed') return '生产保护（未自动探测）';
  return '尚未探测';
}

function buildKvItems(card: EnvCardItem): KeyValueItem[] {
  return [
    {
      label: '环境别名',
      value: card.aliases.length > 0 ? card.aliases.join(', ') : '—',
      mono: true,
    },
    {
      label: '连通状态',
      value: statusText(card.status),
    },
    {
      label: '探测耗时',
      value: card.ms !== null ? formatDurationMs(card.ms) : '—',
      mono: true,
      num: true,
    },
    {
      label: '默认环境',
      value: card.isDefault ? '是（默认查询环境）' : '否',
    },
    {
      label: '状态详情',
      value: card.detail || '—',
    },
  ];
}

async function fetchEnvs(forceRefresh = false): Promise<void> {
  loading.value = true;
  error.value = null;
  const [envsRes, overviewRes] = await Promise.allSettled([
    invokeAdminTool<ElkEnvsToolResult>('elk_envs', {}),
    getOverview(forceRefresh),
  ]);

  const errors: string[] = [];

  if (envsRes.status === 'fulfilled') {
    envsMeta.value = envsRes.value.environments ?? [];
    defaultEnv.value = envsRes.value.default ?? '';
  } else {
    errors.push(formatApiError(envsRes.reason, '获取 ELK 环境列表失败'));
  }

  if (overviewRes.status === 'fulfilled') {
    const snap = overviewRes.value.snapshots?.elk_connectivity;
    connectivityData.value = snap?.data ?? null;
    collectedAt.value = snap?.collected_at ?? null;
    if (!defaultEnv.value && snap?.data?.default_env) {
      defaultEnv.value = snap.data.default_env;
    }
  } else {
    errors.push(formatApiError(overviewRes.reason, '获取连通性快照失败'));
  }

  if (errors.length === 2) {
    error.value = errors.join('；');
  } else if (errors.length === 1 && cards.value.length === 0) {
    error.value = errors[0];
  }

  emit('update:count', cards.value.length);
  loading.value = false;
}

async function handlePing(card: EnvCardItem): Promise<void> {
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

onMounted(() => {
  void fetchEnvs(false);
});
</script>

<template>
  <div class="stack">
    <div class="row">
      <span class="muted text-sm">
        非生产环境通过后台快照自动巡检，生产环境严格遵循按需手动确认探测原则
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
      正在加载 ELK 环境状态…
    </div>

    <div v-else-if="cards.length === 0" class="panel empty-state">
      未发现已配置的 ELK 环境
    </div>

    <div v-else class="grid-3">
      <section
        v-for="card in cards"
        :key="card.name"
        class="panel panel-pad stack env-card"
      >
        <div class="row">
          <div class="flex gap-1-5">
            <StatusDot :tone="statusDotTone(card.status)" />
            <strong class="mono text-lg">{{ card.name }}</strong>
            <StatusBadge v-if="card.isDefault" tone="info">默认</StatusBadge>
          </div>
          <StatusBadge v-if="card.production" tone="error">PROD</StatusBadge>
          <StatusBadge v-else>非生产</StatusBadge>
        </div>

        <KeyValueGrid :items="buildKvItems(card)" />

        <CodeViewer
          v-if="card.output"
          :content="card.output"
          wrap
        />

        <div class="row pt-2-5 border-t mt-auto">
          <span class="muted mono text-xs truncate flex-1 min-w-0">
            <template v-if="card.ms !== null">{{ formatDurationMs(card.ms) }} · </template>
            {{ statusText(card.status) }}
          </span>
          <button
            type="button"
            class="btn btn-sm shrink-0"
            :disabled="
              !writeEnabled ||
                pingingEnv === card.name ||
                (card.production && !user?.prod)
            "
            :title="
              !writeEnabled
                ? '当前为只读模式'
                : card.production && !user?.prod
                  ? '当前账号无 prod 权限'
                  : `对 ${card.name} 执行 elk_ping`
            "
            @click="handlePing(card)"
          >
            {{ pingingEnv === card.name ? '探测中…' : 'Ping 探测' }}
          </button>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.env-card {
  height: 100%;
}
</style>
