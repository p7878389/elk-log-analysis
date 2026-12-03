<script setup lang="ts">
import { computed } from 'vue';
import SparklineChart from '@/components/charts/SparklineChart.vue';
import KpiCard from '@/components/ui/KpiCard.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import type { OverviewCalls24hData, OverviewResponse } from '@/types/api';
import type { ChartTone, StatusTone } from '@/types/ui';

const props = defineProps<{
  overview: OverviewResponse | null;
  callsData: OverviewCalls24hData | null;
  callsLoading: boolean;
  callsError: string | null;
  timeWindow: '24h' | '7d';
}>();

const { navigate } = useNav();
const { formatBytes, formatDurationMs, formatNumber } = useFormat();

const storageSnap = computed(() => props.overview?.snapshots?.storage ?? null);
const elkSnap = computed(() => props.overview?.snapshots?.elk_connectivity ?? null);
const calls24hSnap = computed(() => props.overview?.snapshots?.calls_24h ?? null);

/* 1. ELK Connectivity KPI */
const elkKpi = computed(() => {
  const snap = elkSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      sub: '正在探测非生产 ELK 连通性...',
      dotTone: 'muted' as StatusTone,
      dots: [] as Array<{ env: string; tone: StatusTone; title: string }>,
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '异常',
      sub: '点击前往系统配置或诊断排查',
      dotTone: 'error' as StatusTone,
      dots: [] as Array<{ env: string; tone: StatusTone; title: string }>,
    };
  }
  const d = snap.data;
  if (!d) {
    return {
      value: '—',
      sub: '暂无环境数据',
      dotTone: 'muted' as StatusTone,
      dots: [] as Array<{ env: string; tone: StatusTone; title: string }>,
    };
  }
  const allOk = d.non_prod_ok >= d.non_prod_total;
  const prodNote = d.prod_count > 0 ? ` · ${d.prod_count} prod 保护` : '';
  const dots = (d.items ?? []).slice(0, 6).map((item) => {
    const tone: StatusTone = item.production
      ? 'warning'
      : item.status === 'ok'
        ? 'success'
        : 'error';
    const title = item.production
      ? `${item.env}: 生产保护（不自动探活）`
      : `${item.env}: ${item.status === 'ok' ? '正常' : '异常'}${typeof item.ms === 'number' ? ` (${item.ms}ms)` : ''}`;
    return { env: item.env, tone, title };
  });
  return {
    value: `${d.non_prod_ok} / ${d.non_prod_total}`,
    sub: `默认 ${d.default_env || '—'}${prodNote}`,
    dotTone: (allOk ? 'success' : 'error') as StatusTone,
    dots,
  };
});

/* 2. MCP Calls Volume + Sparkline KPI */
const callsLabel = computed(() =>
  props.timeWindow === '7d' ? '近 7d MCP 调用' : '近 24h MCP 调用',
);

const callsKpi = computed(() => {
  const is24h = props.timeWindow === '24h';
  const snap = is24h ? calls24hSnap.value : null;
  const d = props.callsData;

  if (props.callsLoading && !d) {
    return {
      value: '—',
      rightMeta: '—',
      sparkValues: [] as number[],
      sparkTone: 'chart-1' as ChartTone,
      emptySub: is24h ? '正在汇总近 24h MCP 调用日志...' : '正在汇总近 7d MCP 调用日志...',
    };
  }
  if (props.callsError && !d) {
    return {
      value: '—',
      rightMeta: '失败',
      sparkValues: [] as number[],
      sparkTone: 'error' as ChartTone,
      emptySub: props.callsError,
    };
  }
  if (is24h && snap?.status === 'error' && !d) {
    return {
      value: '—',
      rightMeta: '失败',
      sparkValues: [] as number[],
      sparkTone: 'error' as ChartTone,
      emptySub: snap.error || '读取调用日志失败',
    };
  }
  if (!d?.summary) {
    return {
      value: '0',
      rightMeta: '—',
      sparkValues: [] as number[],
      sparkTone: 'chart-1' as ChartTone,
      emptySub: '当前窗口暂无调用记录',
    };
  }

  const s = d.summary;
  const okPct = Math.max(0, Math.min(100, 100 - (s.fail_rate ?? 0)));
  const okRate = s.total > 0 ? `${okPct.toFixed(1)}%` : '—';
  const sparkValues = (d.trend ?? []).map((b) => b.total ?? 0);
  const sparkTone: ChartTone =
    s.fail_rate >= 10 ? 'error' : s.fail_rate >= 3 ? 'warning' : 'chart-1';

  return {
    value: formatNumber(s.total),
    rightMeta: okRate,
    sparkValues,
    sparkTone,
    emptySub: '',
  };
});

/* 3. Latency & Activity KPI */
const latencyLabel = computed(() =>
  props.timeWindow === '7d' ? '近 7d 响应延迟' : '近 24h 响应延迟',
);

const latencyKpi = computed(() => {
  const s = props.callsData?.summary;
  if (props.callsLoading && !s) {
    return {
      value: '—',
      unit: '',
      rightMeta: '',
      activeUsers: 0,
      prodCalls: 0,
      hasData: false,
      fallbackSub: '正在统计延迟与活跃度...',
    };
  }
  if (!s) {
    return {
      value: '—',
      unit: '',
      rightMeta: '',
      activeUsers: 0,
      prodCalls: 0,
      hasData: false,
      fallbackSub: '当前窗口暂无延迟数据',
    };
  }

  const primaryMs = typeof s.p50_ms === 'number' ? s.p50_ms : s.avg_ms;
  const activeUsers = s.active_users ?? props.callsData?.by_user?.length ?? 0;
  const prodCalls = s.prod_calls ?? 0;
  return {
    value: s.total > 0 ? formatDurationMs(primaryMs) : '—',
    unit: s.total > 0 && typeof s.p95_ms === 'number' ? `/ P95 ${formatDurationMs(s.p95_ms)}` : '',
    rightMeta: s.total > 0 ? `均值 ${formatDurationMs(s.avg_ms)}` : '',
    activeUsers,
    prodCalls,
    hasData: true,
    fallbackSub: '',
  };
});

/* 4. Disk Usage & Reclaimable KPI */
const diskKpi = computed(() => {
  const snap = storageSnap.value;
  if (!snap || snap.status === 'unprobed') {
    return {
      value: '—',
      unit: '',
      pctText: '',
      sub: '正在后台扫描磁盘与缓存卷...',
      dotTone: 'muted' as StatusTone,
    };
  }
  if (snap.status === 'error' && !snap.data) {
    return {
      value: '异常',
      unit: '',
      pctText: '',
      sub: snap.error || '磁盘扫描失败',
      dotTone: 'error' as StatusTone,
    };
  }
  const d = snap.data;
  if (!d) {
    return {
      value: '—',
      unit: '',
      pctText: '',
      sub: '暂无磁盘数据',
      dotTone: 'muted' as StatusTone,
    };
  }
  const gb = 1024 * 1024 * 1024;
  const usedVal =
    d.disk_total_bytes >= gb
      ? (d.disk_used_bytes / gb).toFixed(1)
      : formatBytes(d.disk_used_bytes);
  const unitVal =
    d.disk_total_bytes >= gb
      ? `/ ${(d.disk_total_bytes / gb).toFixed(1)} GB`
      : `/ ${formatBytes(d.disk_total_bytes)}`;
  const cacheTotal = (d.worktrees_bytes ?? 0) + (d.repos_bytes ?? 0);
  const reclaimable = d.reclaimable_bytes ?? 0;
  const pct = typeof d.disk_used_pct === 'number' ? d.disk_used_pct : 0;
  const dotTone: StatusTone = pct >= 85 ? 'error' : pct >= 75 ? 'warning' : 'success';
  const tailText =
    reclaimable > 0
      ? `可回收 ${formatBytes(reclaimable)}`
      : `剩余 ${formatBytes(d.disk_free_bytes)}`;

  return {
    value: usedVal,
    unit: unitVal,
    pctText: `${pct.toFixed(1)}%`,
    sub: `缓存 ${formatBytes(cacheTotal)} · ${tailText}`,
    dotTone,
  };
});

/* 5. Repos & Indexes Readiness KPI */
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
    return {
      value: '—',
      unit: '',
      sub: '暂无仓库数据',
      dotTone: 'muted' as StatusTone,
    };
  }
  const wc = d.worktree_counts ?? {
    fresh: 0,
    stale: 0,
    building: 0,
    failed: 0,
    missing: 0,
    residue: 0,
    total: 0,
  };
  const gn = props.overview?.gitnexus;
  const gnOnline = Boolean(gn && gn.enabled && gn.pid && !gn.error);
  const gnLabel = !gn?.enabled ? 'GitNexus 关闭' : gnOnline ? 'GitNexus 在线' : 'GitNexus 离线';
  const runningTasks = props.overview?.tasks_summary?.running ?? 0;

  const dotTone: StatusTone =
    wc.failed > 0 || (gn?.enabled && !gnOnline)
      ? 'warning'
      : wc.building > 0
        ? 'info'
        : 'success';

  const parts = [
    `WT ${wc.total}`,
    `构建 ${wc.building}`,
    `失败 ${wc.failed}`,
    gnLabel,
  ];
  if (runningTasks > 0) parts.push(`任务 ${runningTasks}`);

  return {
    value: String(d.repo_count ?? 0),
    unit: `/ ${wc.fresh} 就绪`,
    sub: parts.join(' · '),
    dotTone,
  };
});
</script>

<template>
  <div class="grid-5">
    <!-- 1. ELK Connectivity -->
    <KpiCard
      clickable
      label="ELK 环境连通"
      :value="elkKpi.value"
      :dot-tone="elkKpi.dotTone"
      :alert-tone="elkKpi.dotTone === 'error' ? 'error' : undefined"
      @click="navigate('system', { systemTab: 'envs' })"
    >
      <template #sub>
        <span v-if="elkKpi.dots.length > 0" class="kpi-env-dots">
          <StatusDot
            v-for="dot in elkKpi.dots"
            :key="dot.env"
            :tone="dot.tone"
            :title="dot.title"
          />
        </span>
        <span>{{ elkKpi.sub }}</span>
      </template>
    </KpiCard>

    <!-- 2. MCP Calls + Sparkline -->
    <KpiCard
      clickable
      :label="callsLabel"
      :value="callsKpi.value"
      :right-meta="callsKpi.rightMeta"
      @click="navigate('audit', { auditTab: 'calls' })"
    >
      <template #sub>
        <div v-if="callsKpi.sparkValues.length > 0" class="kpi-sparkline">
          <SparklineChart
            :values="callsKpi.sparkValues"
            :tone="callsKpi.sparkTone"
            :aria-label="`${callsLabel}趋势微图`"
          />
        </div>
        <span v-else>{{ callsKpi.emptySub }}</span>
      </template>
    </KpiCard>

    <!-- 3. Latency & Activity -->
    <KpiCard
      clickable
      :label="latencyLabel"
      :value="latencyKpi.value"
      :unit="latencyKpi.unit"
      :right-meta="latencyKpi.rightMeta || undefined"
      :alert-tone="latencyKpi.prodCalls > 0 ? 'warning' : undefined"
      @click="navigate('audit', { auditTab: 'calls' })"
    >
      <template #sub>
        <template v-if="latencyKpi.hasData">
          <span>活跃成员 {{ formatNumber(latencyKpi.activeUsers) }} · </span>
          <span :class="latencyKpi.prodCalls > 0 ? 'text-error font-semibold' : 'muted'">
            生产调用 {{ formatNumber(latencyKpi.prodCalls) }} 次
          </span>
        </template>
        <span v-else>{{ latencyKpi.fallbackSub }}</span>
      </template>
    </KpiCard>

    <!-- 4. Disk Usage & Reclaimable -->
    <KpiCard
      clickable
      label="磁盘占用与可回收"
      :value="diskKpi.value"
      :unit="diskKpi.unit"
      :sub="diskKpi.sub"
      :alert-tone="
        diskKpi.dotTone === 'error'
          ? 'error'
          : diskKpi.dotTone === 'warning'
            ? 'warning'
            : undefined
      "
      @click="navigate('storage')"
    >
      <template #label-right>
        <StatusDot :tone="diskKpi.dotTone" />
        <span v-if="diskKpi.pctText" class="mono num">{{ diskKpi.pctText }}</span>
      </template>
    </KpiCard>

    <!-- 5. Repos & Indexes -->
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
</template>
