<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { formatApiError, getCallsLogs, getOverview, syncRepos } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type {
  CallsLogResponse,
  OverviewCalls24hData,
  OverviewResponse,
  SnapshotEnvelope,
} from '@/types/api';
import type { SegmentedOption, StatusTone } from '@/types/ui';
import OverviewInsightsRow from './OverviewInsightsRow.vue';
import OverviewKpiStrip from './OverviewKpiStrip.vue';
import OverviewOpsRow from './OverviewOpsRow.vue';
import OverviewTelemetryRow from './OverviewTelemetryRow.vue';

const POLL_INTERVAL_MS = 1800;

type TimeWindow = '24h' | '7d';
type AutoRefreshStr = '0' | '15' | '30';

const TIME_WINDOW_OPTIONS: SegmentedOption<TimeWindow>[] = [
  { value: '24h', label: '24h' },
  { value: '7d', label: '7d' },
];

const AUTO_REFRESH_OPTIONS: SegmentedOption<AutoRefreshStr>[] = [
  { value: '0', label: '关' },
  { value: '15', label: '15s' },
  { value: '30', label: '30s' },
];

const { user, writeEnabled, writeHint } = useAuth();
const { bigScreenMode, toggleBigScreen, navigate, goToDoctorAndRun, updateShellMeta } = useNav();
const { openGcDrawer } = useDrawer();
const { dispatchTask } = useTasks();
const { showToast } = useToast();
const { formatBytesCompactG, formatDurationSec, formatShortTime } = useFormat();

const overview = ref<OverviewResponse | null>(null);
const loading = ref(true);
const refreshingManual = ref(false);
const error = ref<string | null>(null);
const syncingRepos = ref(false);

const timeWindow = ref<TimeWindow>('24h');
const autoRefreshSec = ref<0 | 15 | 30>(0);
const calls7d = ref<CallsLogResponse | null>(null);
const calls7dLoading = ref(false);
const calls7dError = ref<string | null>(null);

const autoRefreshStr = computed<AutoRefreshStr>({
  get: () => String(autoRefreshSec.value) as AutoRefreshStr,
  set: (v) => {
    autoRefreshSec.value = v === '15' ? 15 : v === '30' ? 30 : 0;
  },
});

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let autoRefreshTimer: ReturnType<typeof setInterval> | null = null;
let requestGen = 0;
let calls7dGen = 0;
let unmounted = false;

const canMutateCode = computed(() => writeEnabled.value && Boolean(user.value?.code));

const mutateCodeTooltip = computed(() => {
  if (!writeEnabled.value) return writeHint.value || '当前处于只读模式（未配置允许写操作的 Origin）';
  if (!user.value?.code) return '当前账号缺少查源码（code）权限';
  return '';
});

function needsPoll(snap: SnapshotEnvelope<unknown> | undefined): boolean {
  if (!snap) return false;
  return Boolean(snap.refreshing || snap.status === 'unprobed');
}

const anySnapshotRefreshing = computed(() => {
  const snaps = overview.value?.snapshots;
  if (!snaps) return false;
  return (
    needsPoll(snaps.storage) ||
    needsPoll(snaps.calls_24h) ||
    needsPoll(snaps.elk_connectivity)
  );
});

const calls24hSnap = computed(() => overview.value?.snapshots?.calls_24h ?? null);
const elkSnap = computed(() => overview.value?.snapshots?.elk_connectivity ?? null);

function parseCollectedAtMs(val: number | string | null | undefined): number | null {
  if (typeof val === 'number' && Number.isFinite(val)) return val < 1e12 ? val * 1000 : val;
  if (typeof val === 'string' && val.trim()) {
    const parsed = Date.parse(val.trim().replace(' ', 'T'));
    return Number.isNaN(parsed) ? null : parsed;
  }
  return null;
}

const latestCollectedAt = computed<number | null>(() => {
  const snaps = overview.value?.snapshots;
  if (!snaps) return null;
  const times = [
    parseCollectedAtMs(snaps.storage?.collected_at),
    parseCollectedAtMs(snaps.calls_24h?.collected_at),
    parseCollectedAtMs(snaps.elk_connectivity?.collected_at),
  ].filter((t): t is number => t !== null);
  if (times.length === 0) return null;
  return Math.max(...times);
});

const overallStatus = computed<{
  headline: string;
  tone: StatusTone;
  healthy: boolean;
}>(() => {
  const ov = overview.value;
  if (!ov) {
    return { headline: '正在加载系统概览', tone: 'muted', healthy: true };
  }
  const snaps = ov.snapshots;
  const elkSnapVal = snaps?.elk_connectivity;
  const elkData = elkSnapVal?.data ?? null;
  const elkDegraded =
    elkSnapVal?.status === 'error' ||
    (elkData !== null && elkData.non_prod_ok < elkData.non_prod_total);
  const gnDown = Boolean(
    ov.gitnexus?.enabled && (!ov.gitnexus?.pid || Boolean(ov.gitnexus?.error)),
  );
  const syncFailed = Boolean(ov.schedulers?.repo_sync?.last_error);

  if (elkDegraded || gnDown) {
    return { headline: '系统存在异常', tone: 'error', healthy: false };
  }

  const stSnap = snaps?.storage;
  const stData = stSnap?.data ?? null;
  const hasWarn =
    Boolean(ov.server?.code_stale) ||
    syncFailed ||
    stSnap?.status === 'error' ||
    snaps?.calls_24h?.status === 'error' ||
    (stData !== null &&
      ((stData.worktree_counts?.failed ?? 0) > 0 || (stData.disk_used_pct ?? 0) >= 85));

  if (hasWarn) {
    return { headline: '系统部分告警', tone: 'warning', healthy: false };
  }

  return { headline: '系统运行正常', tone: 'success', healthy: true };
});

function syncShellMetaFromOverview(data: OverviewResponse): void {
  const s = data?.server;
  const st = data?.snapshots?.storage?.data ?? null;
  const gn = data?.gitnexus;
  const cacheBytes = st ? (st.worktrees_bytes ?? 0) + (st.repos_bytes ?? 0) : 0;
  const diskLabel = st
    ? formatBytesCompactG(cacheBytes > 0 ? cacheBytes : st.disk_used_bytes)
    : '';

  const elkSnapVal = data?.snapshots?.elk_connectivity;
  const elkData = elkSnapVal?.data ?? null;
  const elkOk =
    elkSnapVal?.status !== 'error' &&
    (!elkData || elkData.non_prod_ok >= elkData.non_prod_total);
  const gnOk = !gn?.enabled || (Boolean(gn?.pid) && !gn?.error);
  const stOk =
    data?.snapshots?.storage?.status !== 'error' &&
    (!st || ((st.worktree_counts?.failed ?? 0) === 0 && (st.disk_used_pct ?? 0) < 85));

  updateShellMeta({
    overviewOk:
      elkOk &&
      gnOk &&
      stOk &&
      !s?.code_stale &&
      !data?.schedulers?.repo_sync?.last_error,
    serverSubtitle: s
      ? `${s.host}:${s.port} · pid ${s.pid} · ${s.write_enabled ? '同源写保护' : '只读模式'}`
      : '',
    storageDiskLabel: diskLabel,
    gitnexusEnabled: Boolean(gn?.enabled),
    gitnexusOnline: Boolean(gn && gn.enabled && gn.pid && !gn.error),
    gitnexusPort: gn?.port ?? null,
  });
}

function clearPollTimer(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function clearAutoRefreshTimer(): void {
  if (autoRefreshTimer !== null) {
    clearInterval(autoRefreshTimer);
    autoRefreshTimer = null;
  }
}

function schedulePollIfNeeded(gen: number, data: OverviewResponse): void {
  clearPollTimer();
  if (unmounted) return;
  const snaps = data?.snapshots;
  if (!snaps) return;
  if (
    !needsPoll(snaps.storage) &&
    !needsPoll(snaps.calls_24h) &&
    !needsPoll(snaps.elk_connectivity)
  ) {
    return;
  }
  pollTimer = setTimeout(() => {
    if (unmounted || gen !== requestGen) return;
    void loadOverview(false, true);
  }, POLL_INTERVAL_MS);
}

async function loadOverview(force = false, silent = false): Promise<void> {
  const gen = ++requestGen;
  clearPollTimer();
  if (!silent) {
    if (overview.value) {
      refreshingManual.value = true;
    } else {
      loading.value = true;
    }
  }
  error.value = null;

  try {
    const data = await getOverview(force);
    if (unmounted || gen !== requestGen) return;
    overview.value = data;
    syncShellMetaFromOverview(data);
    schedulePollIfNeeded(gen, data);
  } catch (err) {
    if (unmounted || gen !== requestGen) return;
    const msg = formatApiError(err, '获取系统概览失败');
    error.value = msg;
    if (force) {
      showToast(msg, { tone: 'error' });
    }
  } finally {
    if (!unmounted && gen === requestGen) {
      loading.value = false;
      refreshingManual.value = false;
    }
  }
}

async function loadCalls7d(silent = false): Promise<void> {
  const gen = ++calls7dGen;
  if (!silent) {
    calls7dLoading.value = true;
  }
  calls7dError.value = null;

  try {
    const res = await getCallsLogs({ days: 7, page: 1, page_size: 1 });
    if (unmounted || gen !== calls7dGen) return;
    calls7d.value = res;
  } catch (err) {
    if (unmounted || gen !== calls7dGen) return;
    calls7dError.value = formatApiError(err, '获取近 7d 调用聚合失败');
  } finally {
    if (!unmounted && gen === calls7dGen) {
      calls7dLoading.value = false;
    }
  }
}

function handleManualRefresh(): void {
  void loadOverview(true, false);
  if (timeWindow.value === '7d') {
    void loadCalls7d(false);
  }
}

const activeCallsData = computed<OverviewCalls24hData | null>(() => {
  if (timeWindow.value === '7d') {
    return calls7d.value;
  }
  return calls24hSnap.value?.data ?? null;
});

const activeCallsLoading = computed(() => {
  if (timeWindow.value === '7d') {
    return calls7dLoading.value && !calls7d.value;
  }
  return (loading.value && !overview.value) || calls24hSnap.value?.status === 'unprobed';
});

const activeCallsError = computed<string | null>(() => {
  if (timeWindow.value === '7d') {
    return calls7dError.value;
  }
  const snap = calls24hSnap.value;
  if (snap?.status === 'error') {
    return snap.error || '近 24h 调用日志采集失败';
  }
  return null;
});

const elkBannerError = computed(() => {
  const snap = elkSnap.value;
  if (snap?.status === 'error' && snap.error) return snap.error;
  return null;
});

async function handleSyncRepos(): Promise<void> {
  if (!canMutateCode.value || syncingRepos.value) return;
  syncingRepos.value = true;
  try {
    await dispatchTask(() => syncRepos(), {
      label: 'GitLab 仓库同步',
      openDrawer: 'tasks',
      onCompleted: () => {
        void loadOverview(true, true);
      },
    });
  } catch (err) {
    showToast(formatApiError(err, '触发仓库同步失败'), { tone: 'error' });
  } finally {
    syncingRepos.value = false;
  }
}

function handleOpenGc(): void {
  const gc = overview.value?.schedulers?.gc;
  openGcDrawer({
    branchDays: gc?.branch_days,
    exactDays: gc?.exact_days,
    onCompleted: () => {
      void loadOverview(true, true);
    },
  });
}

watch(timeWindow, (next) => {
  if (next === '7d') {
    void loadCalls7d(Boolean(calls7d.value));
  }
});

watch(autoRefreshSec, (sec) => {
  clearAutoRefreshTimer();
  if (sec > 0 && !unmounted) {
    autoRefreshTimer = setInterval(() => {
      if (unmounted) return;
      void loadOverview(false, true);
      if (timeWindow.value === '7d') {
        void loadCalls7d(true);
      }
    }, sec * 1000);
  }
});

onMounted(() => {
  void loadOverview(false, false);
});

onBeforeUnmount(() => {
  unmounted = true;
  requestGen += 1;
  calls7dGen += 1;
  clearPollTimer();
  clearAutoRefreshTimer();
});
</script>

<template>
  <div class="stack-lg">
    <!-- Top Command Header -->
    <div class="row">
      <div class="stack-xs">
        <div class="flex">
          <h1>{{ overallStatus.headline }}</h1>
          <StatusBadge
            v-if="overview?.server"
            :tone="overview.server.code_stale ? 'warning' : overallStatus.tone"
            dot
          >
            在线 {{ formatDurationSec(overview.server.uptime_sec) }} ·
            {{ overview.server.code_stale ? '源码已变更，建议重启' : '代码最新' }}
          </StatusBadge>
          <StatusBadge v-if="anySnapshotRefreshing" tone="info" dot pulse>
            快照更新中
          </StatusBadge>
        </div>
        <p class="muted text-sm">
          首屏仅读取后台快照，不阻塞目录扫描；生产环境默认不自动探活
          <template v-if="latestCollectedAt">
            · 最近快照 <span class="mono num">{{ formatShortTime(latestCollectedAt) }}</span>
          </template>
        </p>
      </div>

      <div class="flex">
        <SegmentedControl
          v-model="timeWindow"
          :options="TIME_WINDOW_OPTIONS"
          compact
        />

        <div class="flex gap-1" title="大屏自动刷新间隔">
          <AppIcon name="clock" size="sm" class="muted" />
          <SegmentedControl
            v-model="autoRefreshStr"
            :options="AUTO_REFRESH_OPTIONS"
            compact
          />
        </div>

        <button
          type="button"
          class="btn"
          :title="bigScreenMode ? '退出大屏模式' : '进入大屏模式'"
          @click="toggleBigScreen"
        >
          <AppIcon :name="bigScreenMode ? 'compress' : 'expand'" size="sm" />
          <span>{{ bigScreenMode ? '退出大屏' : '大屏模式' }}</span>
        </button>

        <button
          type="button"
          class="btn"
          :disabled="refreshingManual || loading"
          @click="handleManualRefresh"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ refreshingManual ? '刷新中...' : '刷新快照' }}</span>
        </button>

        <button
          type="button"
          class="btn"
          @click="goToDoctorAndRun"
        >
          运行系统体检
        </button>

        <button
          type="button"
          class="btn btn-primary"
          :disabled="!canMutateCode || syncingRepos || Boolean(overview?.schedulers?.repo_sync?.running)"
          :title="mutateCodeTooltip || undefined"
          @click="handleSyncRepos"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ syncingRepos || overview?.schedulers?.repo_sync?.running ? '同步中...' : '立即同步仓库' }}</span>
        </button>
      </div>
    </div>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="loadOverview(true, false)">重试</button>
      </template>
    </NoticeBanner>

    <NoticeBanner v-if="elkBannerError" tone="warn">
      <span>{{ elkBannerError }}</span>
      <template #actions>
        <button
          type="button"
          class="btn btn-sm"
          @click="navigate('system', { systemTab: 'envs' })"
        >
          配置 ELK 环境 →
        </button>
      </template>
    </NoticeBanner>

    <NoticeBanner v-if="timeWindow === '7d' && calls7dError" tone="warn">
      <span>{{ calls7dError }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="loadCalls7d(false)">重试</button>
      </template>
    </NoticeBanner>

    <!-- Layer 1: 5 Enhanced KPI Cards -->
    <OverviewKpiStrip
      :overview="overview"
      :calls-data="activeCallsData"
      :calls-loading="activeCallsLoading"
      :calls-error="activeCallsError"
      :time-window="timeWindow"
    />

    <!-- Layer 2: Main Telemetry Row -->
    <OverviewTelemetryRow
      :calls-data="activeCallsData"
      :calls-loading="activeCallsLoading"
      :calls-error="activeCallsError"
      :time-window="timeWindow"
    />

    <!-- Layer 3: 3-Column Bento Insights -->
    <OverviewInsightsRow
      :overview="overview"
      :calls-data="activeCallsData"
      :calls-loading="activeCallsLoading"
      :write-enabled="writeEnabled"
      :write-hint="writeHint"
      @open-gc="handleOpenGc"
    />

    <!-- Layer 4: Core Processes & Dynamic Feed -->
    <OverviewOpsRow
      :overview="overview"
      :loading="loading"
      :calls-data="activeCallsData"
      :calls-loading="activeCallsLoading"
      :calls-error="activeCallsError"
      :time-window="timeWindow"
      :can-mutate-code="canMutateCode"
      :write-enabled="writeEnabled"
      :write-hint="writeHint"
      :mutate-code-tooltip="mutateCodeTooltip"
      :syncing-repos="syncingRepos"
      :any-snapshot-refreshing="anySnapshotRefreshing"
      :latest-collected-at="latestCollectedAt"
      @sync-repos="handleSyncRepos"
      @open-gc="handleOpenGc"
    />
  </div>
</template>
