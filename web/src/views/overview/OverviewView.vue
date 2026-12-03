<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { formatApiError, getOverview, syncRepos } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import KpiCard from '@/components/ui/KpiCard.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { CallItem, OverviewResponse, SnapshotEnvelope } from '@/types/api';
import type { StatusTone } from '@/types/ui';

const POLL_INTERVAL_MS = 1800;

const { user, writeEnabled, writeHint } = useAuth();
const { navigate, openOpLog, goToDoctorAndRun, updateShellMeta } = useNav();
const { openCallDetailDrawer, openGcDrawer } = useDrawer();
const { dispatchTask } = useTasks();
const { showToast } = useToast();
const {
  formatBytes,
  formatBytesCompactG,
  formatClockHM,
  formatDurationMs,
  formatDurationSec,
  formatNumber,
  formatShortTime,
} = useFormat();

const overview = ref<OverviewResponse | null>(null);
const loading = ref(true);
const refreshingManual = ref(false);
const error = ref<string | null>(null);
const syncingRepos = ref(false);

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let requestGen = 0;
let unmounted = false;

const canMutateCode = computed(() => writeEnabled.value && Boolean(user.value?.code));

const mutateCodeTooltip = computed(() => {
  if (!writeEnabled.value) return writeHint.value || '当前处于只读模式（未配置允许写操作的 Origin）';
  if (!user.value?.code) return '当前账号缺少查源码（code）权限';
  return '';
});

function needsPoll(snap: SnapshotEnvelope<unknown> | undefined): boolean {
  if (!snap) return false;
  return snap.refreshing || snap.status === 'unprobed';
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

const storageSnap = computed(() => overview.value?.snapshots.storage ?? null);
const callsSnap = computed(() => overview.value?.snapshots.calls_24h ?? null);
const elkSnap = computed(() => overview.value?.snapshots.elk_connectivity ?? null);

const latestCollectedAt = computed<number | null>(() => {
  const snaps = overview.value?.snapshots;
  if (!snaps) return null;
  const times = [
    snaps.storage.collected_at,
    snaps.calls_24h.collected_at,
    snaps.elk_connectivity.collected_at,
  ].filter((t): t is number => typeof t === 'number' && Number.isFinite(t));
  if (times.length === 0) return null;
  return Math.max(...times);
});

const gitnexusOnline = computed(() => {
  const gn = overview.value?.gitnexus;
  return Boolean(gn && gn.enabled && gn.pid && !gn.error);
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
  const elkData = ov.snapshots.elk_connectivity.data;
  const elkDegraded =
    ov.snapshots.elk_connectivity.status === 'error' ||
    (elkData !== null && elkData.non_prod_ok < elkData.non_prod_total);
  const gnDown = ov.gitnexus.enabled && (!ov.gitnexus.pid || Boolean(ov.gitnexus.error));
  const syncFailed = Boolean(ov.schedulers.repo_sync.last_error);

  if (elkDegraded || gnDown) {
    return { headline: '系统存在异常', tone: 'error', healthy: false };
  }

  const stData = ov.snapshots.storage.data;
  const hasWarn =
    ov.server.code_stale ||
    syncFailed ||
    ov.snapshots.storage.status === 'error' ||
    ov.snapshots.calls_24h.status === 'error' ||
    (stData !== null && (stData.worktree_counts.failed > 0 || stData.disk_used_pct >= 85));

  if (hasWarn) {
    return { headline: '系统部分告警', tone: 'warning', healthy: false };
  }

  return { headline: '系统运行正常', tone: 'success', healthy: true };
});

function syncShellMetaFromOverview(data: OverviewResponse): void {
  const s = data.server;
  const st = data.snapshots.storage.data;
  const gn = data.gitnexus;
  const cacheBytes = st ? st.worktrees_bytes + st.repos_bytes : 0;
  const diskLabel = st
    ? formatBytesCompactG(cacheBytes > 0 ? cacheBytes : st.disk_used_bytes)
    : '';

  const elkData = data.snapshots.elk_connectivity.data;
  const elkOk =
    data.snapshots.elk_connectivity.status !== 'error' &&
    (!elkData || elkData.non_prod_ok >= elkData.non_prod_total);
  const gnOk = !gn.enabled || (Boolean(gn.pid) && !gn.error);
  const stOk =
    data.snapshots.storage.status !== 'error' &&
    (!st || (st.worktree_counts.failed === 0 && st.disk_used_pct < 85));

  updateShellMeta({
    overviewOk: elkOk && gnOk && stOk && !s.code_stale && !data.schedulers.repo_sync.last_error,
    serverSubtitle: `${s.host}:${s.port} · pid ${s.pid} · ${s.write_enabled ? '同源写保护' : '只读模式'}`,
    storageDiskLabel: diskLabel,
    gitnexusEnabled: gn.enabled,
    gitnexusOnline: Boolean(gn.enabled && gn.pid && !gn.error),
    gitnexusPort: gn.port,
  });
}

function clearPollTimer(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePollIfNeeded(gen: number, data: OverviewResponse): void {
  clearPollTimer();
  if (unmounted) return;
  const snaps = data.snapshots;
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

/* KPI 1: ELK Connectivity */
const elkKpi = computed(() => {
  const snap = elkSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      sub: '正在探测非生产 ELK 连通性...',
      dotTone: 'muted' as StatusTone,
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '异常',
      sub: '点击前往系统配置或诊断排查',
      dotTone: 'error' as StatusTone,
    };
  }
  const d = snap.data;
  if (!d) {
    return { value: '—', sub: '暂无环境数据', dotTone: 'muted' as StatusTone };
  }
  const allOk = d.non_prod_ok >= d.non_prod_total;
  const prodNote = d.prod_count > 0 ? ` · ${d.prod_count} 个 prod 保护` : '';
  return {
    value: `${d.non_prod_ok} / ${d.non_prod_total}`,
    sub: `非生产可用 · 默认 ${d.default_env || '—'}${prodNote}`,
    dotTone: (allOk ? 'success' : 'error') as StatusTone,
  };
});

/* KPI 2: 24h MCP Calls */
const callsKpi = computed(() => {
  const snap = callsSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      rightMeta: '—',
      sub: '正在汇总近 24h MCP 调用日志...',
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '—',
      rightMeta: '失败',
      sub: snap.error || '读取调用日志失败',
    };
  }
  const d = snap.data;
  if (!d) {
    return { value: '0', rightMeta: '—', sub: '近 24h 暂无调用记录' };
  }
  const s = d.summary;
  const okPct = Math.max(0, Math.min(100, 100 - s.fail_rate));
  const okRate = s.total > 0 ? `${okPct.toFixed(1)}%` : '—';
  const subParts = [`P95 ${formatDurationMs(s.p95_ms)}`];
  if (s.fail > 0) subParts.push(`失败 ${s.fail} 次`);
  subParts.push(`运行时自愈 ${s.healed_total} 次`);
  return {
    value: formatNumber(s.total),
    rightMeta: okRate,
    sub: subParts.join(' · '),
  };
});

/* KPI 3: Disk Usage */
const diskKpi = computed(() => {
  const snap = storageSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      unit: '',
      sub: '正在后台扫描磁盘与缓存卷...',
      dotTone: 'muted' as StatusTone,
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '异常',
      unit: '',
      sub: snap.error || '磁盘扫描失败',
      dotTone: 'error' as StatusTone,
    };
  }
  const d = snap.data;
  if (!d) {
    return { value: '—', unit: '', sub: '暂无磁盘数据', dotTone: 'muted' as StatusTone };
  }
  const gb = 1024 * 1024 * 1024;
  const usedVal = d.disk_total_bytes >= gb
    ? (d.disk_used_bytes / gb).toFixed(1)
    : formatBytes(d.disk_used_bytes);
  const unitVal = d.disk_total_bytes >= gb
    ? `/ ${(d.disk_total_bytes / gb).toFixed(1)} GB`
    : `/ ${formatBytes(d.disk_total_bytes)}`;
  const cacheTotal = d.worktrees_bytes + d.repos_bytes;
  const dotTone: StatusTone =
    d.disk_used_pct >= 85 ? 'error' : d.disk_used_pct >= 75 ? 'warning' : 'success';
  return {
    value: usedVal,
    unit: unitVal,
    sub: `分区已用 ${d.disk_used_pct.toFixed(1)}% · 缓存 ${formatBytes(cacheTotal)} · 剩余 ${formatBytes(d.disk_free_bytes)}`,
    dotTone,
  };
});

/* KPI 4: Repos & Indexes */
const repoKpi = computed(() => {
  const snap = storageSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      unit: '',
      sub: '正在统计仓库与索引状态...',
      dotTone: 'muted' as StatusTone,
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '异常',
      unit: '',
      sub: snap.error || '索引状态采集失败',
      dotTone: 'error' as StatusTone,
    };
  }
  const d = snap.data;
  if (!d) {
    return { value: '—', unit: '', sub: '暂无仓库数据', dotTone: 'muted' as StatusTone };
  }
  const wc = d.worktree_counts;
  const dotTone: StatusTone =
    wc.failed > 0 ? 'warning' : wc.building > 0 ? 'info' : 'success';
  const parts = [`Worktree ${wc.total}`, `构建中 ${wc.building}`, `失败 ${wc.failed}`];
  if (wc.residue > 0) parts.push(`残留 ${wc.residue}`);
  return {
    value: String(d.repo_count),
    unit: `/ ${wc.fresh} 就绪`,
    sub: parts.join(' · '),
    dotTone,
  };
});

const elkBannerError = computed(() => {
  const snap = elkSnap.value;
  if (snap?.status === 'error' && snap.error) return snap.error;
  return null;
});

const buildingCount = computed(() => storageSnap.value?.data?.worktree_counts.building ?? 0);

const onDemandCloneCount = computed(() => {
  const clones = overview.value?.schedulers.on_demand_clones;
  return clones ? Object.keys(clones).length : 0;
});

const originProtectionText = computed(() => {
  const s = overview.value?.server;
  if (!s) return '';
  if (s.write_enabled) {
    return `同源写保护已就绪 (${s.admin_origin_source})`;
  }
  return '未配置允许写操作的 Origin（只读模式）';
});

const repoSyncSubText = computed(() => {
  const rs = overview.value?.schedulers.repo_sync;
  if (!rs) return '—';
  if (!rs.enabled) return '未配置 GitLab 自动同步（ELK_GITLAB_URL / Token 未就绪）';
  const parts = [`每 ${formatDurationSec(rs.interval_sec)}`];
  if (rs.total_projects > 0) parts.push(`托管 ${rs.total_projects} 仓`);
  parts.push(`上次 ${rs.last_finished ? formatClockHM(rs.last_finished) : '暂无'}`);
  parts.push(`下次 ${rs.next_run ? formatClockHM(rs.next_run) : '—'}`);
  return parts.join(' · ');
});

const recentIncidents = computed<CallItem[]>(() => {
  return callsSnap.value?.data?.recent_incidents ?? [];
});

function incidentDotTone(item: CallItem): StatusTone {
  if (!item.ok) {
    if (item.cat === 'prod_guard' || item.cat === 'slow_guard') return 'warning';
    return 'error';
  }
  return 'info';
}

function incidentBadgeTone(item: CallItem): StatusTone {
  if (!item.ok) {
    if (item.cat === 'prod_guard' || item.cat === 'slow_guard') return 'warning';
    return 'error';
  }
  return 'info';
}

function incidentBadgeText(item: CallItem): string {
  if (item.ok && item.healed && item.healed.length > 0) return '自愈';
  if (!item.ok) return item.cat || '失败';
  return '正常';
}

function incidentSummary(item: CallItem): string {
  if (item.err) return item.err;
  if (item.healed && item.healed.length > 0) {
    const first = item.healed[0];
    if (typeof first === 'string') return `运行时自愈：${first}`;
    if (first && typeof first === 'object') {
      const text =
        (typeof first.reason === 'string' && first.reason) ||
        (typeof first.action === 'string' && first.action) ||
        (typeof first.message === 'string' && first.message) ||
        JSON.stringify(first);
      return `运行时自愈：${text}`;
    }
    return `运行时自愈 ${item.healed.length} 项`;
  }
  if (item.args && item.args.length > 0) {
    return `参数：${item.args.join(', ')}`;
  }
  return '点击查看完整调用详情';
}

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
  const gc = overview.value?.schedulers.gc;
  openGcDrawer({
    branchDays: gc?.branch_days,
    exactDays: gc?.exact_days,
    onCompleted: () => {
      void loadOverview(true, true);
    },
  });
}

onMounted(() => {
  void loadOverview(false, false);
});

onBeforeUnmount(() => {
  unmounted = true;
  requestGen += 1;
  clearPollTimer();
});
</script>

<template>
  <div class="stack-lg">
    <!-- Top Status Header -->
    <div class="row">
      <div class="stack-xs">
        <div class="flex">
          <h1>{{ overallStatus.headline }}</h1>
          <StatusBadge
            v-if="overview"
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
        <button
          type="button"
          class="btn"
          :disabled="refreshingManual || loading"
          @click="loadOverview(true, false)"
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
          :disabled="!canMutateCode || syncingRepos || Boolean(overview?.schedulers.repo_sync.running)"
          :title="mutateCodeTooltip || undefined"
          @click="handleSyncRepos"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ syncingRepos || overview?.schedulers.repo_sync.running ? '同步中...' : '立即同步仓库' }}</span>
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

    <!-- 4 Clickable KPI Cards -->
    <div class="grid-4">
      <KpiCard
        clickable
        label="ELK 环境连通"
        :value="elkKpi.value"
        :sub="elkKpi.sub"
        :dot-tone="elkKpi.dotTone"
        :alert-tone="elkKpi.dotTone === 'error' ? 'error' : undefined"
        @click="navigate('system', { systemTab: 'envs' })"
      />
      <KpiCard
        clickable
        label="近 24h MCP 调用"
        :value="callsKpi.value"
        :right-meta="callsKpi.rightMeta"
        :sub="callsKpi.sub"
        @click="navigate('audit', { auditTab: 'calls' })"
      />
      <KpiCard
        clickable
        label="磁盘占用"
        :value="diskKpi.value"
        :unit="diskKpi.unit"
        :sub="diskKpi.sub"
        :dot-tone="diskKpi.dotTone"
        :alert-tone="
          diskKpi.dotTone === 'error'
            ? 'error'
            : diskKpi.dotTone === 'warning'
              ? 'warning'
              : undefined
        "
        @click="navigate('storage')"
      />
      <KpiCard
        clickable
        label="仓库与索引就绪"
        :value="repoKpi.value"
        :unit="repoKpi.unit"
        :sub="repoKpi.sub"
        :dot-tone="repoKpi.dotTone"
        :alert-tone="repoKpi.dotTone === 'warning' ? 'warning' : undefined"
        @click="navigate('storage')"
      />
    </div>

    <!-- 2-Column Split: Core Processes & Schedulers + Recent 24h Incidents -->
    <div class="grid-split">
      <section class="panel">
        <div class="panel-head">
          <h2>核心进程与后台调度</h2>
          <span class="subtle mono num text-xs">
            {{
              anySnapshotRefreshing
                ? '后台快照刷新中...'
                : latestCollectedAt
                  ? `快照更新于 ${formatShortTime(latestCollectedAt)}`
                  : '等待快照'
            }}
          </span>
        </div>

        <div v-if="loading && !overview" class="empty-state">
          正在加载核心进程与后台调度状态...
        </div>

        <div v-else-if="overview">
          <!-- 1. elk-mcp HTTP Server -->
          <div class="panel-list-item">
            <div class="stack-xs flex-1 min-w-0">
              <div class="flex gap-1-5">
                <strong>{{ overview.server.name || 'elk-mcp' }} HTTP Server</strong>
                <span class="mono subtle text-xs">
                  v{{ overview.server.version }} · pid {{ overview.server.pid }}
                </span>
              </div>
              <div class="muted text-sm truncate">
                <span class="mono">{{ overview.server.host }}:{{ overview.server.port }}</span>
                · {{ originProtectionText }}
              </div>
            </div>
            <StatusBadge
              :tone="overview.server.code_stale ? 'warning' : 'success'"
              dot
            >
              {{ overview.server.code_stale ? '待重启' : '运行中' }}
            </StatusBadge>
          </div>

          <!-- 2. Managed GitNexus MCP -->
          <div class="panel-list-item">
            <div class="stack-xs flex-1 min-w-0">
              <div class="flex gap-1-5">
                <strong>托管 GitNexus MCP</strong>
                <span v-if="overview.gitnexus.pid" class="mono subtle text-xs">
                  pid {{ overview.gitnexus.pid }}
                </span>
                <StatusBadge
                  v-if="!overview.gitnexus.enabled"
                  tone="muted"
                >
                  未启用
                </StatusBadge>
                <StatusBadge
                  v-else-if="!gitnexusOnline"
                  tone="error"
                  dot
                >
                  离线
                </StatusBadge>
              </div>
              <div class="muted text-sm truncate">
                <template v-if="!overview.gitnexus.enabled">
                  未启用托管 GitNexus 子进程
                </template>
                <template v-else>
                  <span class="mono">
                    {{ overview.gitnexus.port ? `127.0.0.1:${overview.gitnexus.port}` : '端口待分配' }}
                  </span>
                  · 重启 {{ overview.gitnexus.restarts }} 次
                  <span v-if="overview.gitnexus.error" class="text-error">
                    · {{ overview.gitnexus.error }}
                  </span>
                </template>
              </div>
            </div>
            <button
              type="button"
              class="btn btn-sm btn-ghost shrink-0"
              @click="openOpLog('gitnexus-mcp.log')"
            >
              日志 →
            </button>
          </div>

          <!-- 3. GitLab Repo Sync -->
          <div class="panel-list-item">
            <div class="stack-xs flex-1 min-w-0">
              <div class="flex gap-1-5">
                <strong>GitLab 仓库同步</strong>
                <StatusBadge
                  v-if="overview.schedulers.repo_sync.running"
                  tone="info"
                  dot
                  pulse
                >
                  同步中
                </StatusBadge>
                <StatusBadge
                  v-else-if="overview.schedulers.repo_sync.last_error"
                  tone="error"
                >
                  上次失败
                </StatusBadge>
              </div>
              <div class="muted text-sm truncate">
                {{ repoSyncSubText }}
              </div>
              <div
                v-if="overview.schedulers.repo_sync.last_error"
                class="text-error text-xs truncate"
              >
                {{ overview.schedulers.repo_sync.last_error }}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-sm shrink-0"
              :disabled="
                !canMutateCode ||
                syncingRepos ||
                overview.schedulers.repo_sync.running ||
                !overview.schedulers.repo_sync.enabled
              "
              :title="
                !overview.schedulers.repo_sync.enabled
                  ? '未配置 GitLab 自动同步'
                  : mutateCodeTooltip || undefined
              "
              @click="handleSyncRepos"
            >
              立即同步
            </button>
          </div>

          <!-- 4. Worktree Auto Refresh -->
          <div class="panel-list-item">
            <div class="stack-xs flex-1 min-w-0">
              <strong>Worktree 自动刷新</strong>
              <div class="muted text-sm truncate">
                <template v-if="!overview.schedulers.worktree_refresh.enabled">
                  未启用后台自动刷新
                </template>
                <template v-else>
                  每 {{ formatDurationSec(overview.schedulers.worktree_refresh.interval_sec) }}
                  ·
                  {{
                    buildingCount > 0
                      ? `正在构建 ${buildingCount} 个索引`
                      : '当前无进行中构建'
                  }}
                  <template v-if="onDemandCloneCount > 0">
                    · 按需克隆任务 {{ onDemandCloneCount }} 个
                  </template>
                </template>
              </div>
            </div>
            <StatusBadge
              v-if="buildingCount > 0"
              tone="info"
              dot
              pulse
            >
              构建中
            </StatusBadge>
            <StatusBadge
              v-else-if="overview.schedulers.worktree_refresh.enabled"
              tone="success"
              dot
            >
              已启用
            </StatusBadge>
            <StatusBadge v-else tone="muted">
              未启用
            </StatusBadge>
          </div>

          <!-- 5. Idle Space GC -->
          <div class="panel-list-item">
            <div class="stack-xs flex-1 min-w-0">
              <strong>闲置空间 GC</strong>
              <div class="muted text-sm truncate">
                分支 {{ overview.schedulers.gc.branch_days }} 天 / 精确提交
                {{ overview.schedulers.gc.exact_days }} 天 · 租约保护
                {{ formatDurationSec(overview.schedulers.gc.lease_sec) }}
              </div>
            </div>
            <button
              type="button"
              class="btn btn-sm btn-ghost text-warning shrink-0"
              :disabled="!writeEnabled"
              :title="!writeEnabled ? writeHint || '当前处于只读模式' : undefined"
              @click="handleOpenGc"
            >
              清理 →
            </button>
          </div>
        </div>
      </section>

      <!-- Right Panel: Recent 24h Incidents & Self-healing -->
      <section class="panel">
        <div class="panel-head">
          <h2>近 24h 异常与自愈动态</h2>
          <button
            type="button"
            class="btn btn-sm btn-ghost"
            @click="navigate('audit', { auditTab: 'calls' })"
          >
            全部调用审计 →
          </button>
        </div>

        <div v-if="callsSnap?.status === 'error' && !callsSnap.data" class="panel-pad">
          <NoticeBanner tone="error">
            {{ callsSnap.error || '近 24h 调用日志采集失败' }}
          </NoticeBanner>
        </div>

        <div
          v-else-if="(loading && !overview) || callsSnap?.status === 'unprobed'"
          class="empty-state"
        >
          正在汇总近 24h 调用异常与自愈事件...
        </div>

        <div v-else-if="recentIncidents.length === 0" class="empty-state">
          <span class="empty-icon" aria-hidden="true">
            <AppIcon name="audit" size="md" />
          </span>
          <span>近 24h 无失败调用或运行时自愈动态</span>
        </div>

        <div v-else>
          <div
            v-for="item in recentIncidents"
            :key="item.id"
            class="panel-list-item clickable"
            @click="openCallDetailDrawer(item.id, item)"
          >
            <div class="stack-xs flex-1 min-w-0">
              <div class="flex gap-1-5">
                <StatusDot :tone="incidentDotTone(item)" />
                <span class="mono font-semibold">{{ item.tool }}</span>
                <span class="subtle mono text-xs">
                  {{ item.user || 'anonymous' }} · {{ item.env || 'default' }}
                </span>
                <StatusBadge :tone="incidentBadgeTone(item)">
                  {{ incidentBadgeText(item) }}
                </StatusBadge>
              </div>
              <div class="muted truncate text-sm">
                {{ incidentSummary(item) }}
              </div>
            </div>
            <div class="stack-xs text-right shrink-0">
              <span class="mono subtle num text-xs">{{ formatShortTime(item.ts) }}</span>
              <span class="mono muted num text-2xs">{{ formatDurationMs(item.ms) }}</span>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>
