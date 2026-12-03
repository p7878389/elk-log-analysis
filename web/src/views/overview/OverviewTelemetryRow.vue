<script setup lang="ts">
import { computed } from 'vue';
import DonutGauge from '@/components/charts/DonutGauge.vue';
import MetricBarList from '@/components/charts/MetricBarList.vue';
import TrafficTrendChart from '@/components/charts/TrafficTrendChart.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import type { OverviewCalls24hData } from '@/types/api';
import type { ChartTone, DonutSegment, MetricBarItem, TrendChartPoint } from '@/types/ui';

const props = defineProps<{
  callsData: OverviewCalls24hData | null;
  callsLoading: boolean;
  callsError: string | null;
  timeWindow: '24h' | '7d';
}>();

const { navigate } = useNav();
const { formatDateTime, formatDurationMs, formatNumber } = useFormat();

const coverage = computed(() => props.callsData?.coverage ?? null);
const summary = computed(() => props.callsData?.summary ?? null);

const isPartialCoverage = computed(() =>
  Boolean(coverage.value && (coverage.value.rotated_truncated || coverage.value.status === 'partial')),
);

const trendPoints = computed<TrendChartPoint[]>(() =>
  (props.callsData?.trend ?? []).map((b) => {
    const total = b.total ?? 0;
    const fail = b.fail ?? 0;
    const ok = typeof b.ok === 'number' ? b.ok : Math.max(0, total - fail);
    return {
      bucket: b.bucket,
      total,
      ok,
      fail,
      avgMs: b.avg_ms ?? 0,
    };
  }),
);

function latencyBucketTone(key: string): ChartTone {
  if (key === 'lt_500') return 'success';
  if (key === '500_2s') return 'chart-1';
  if (key === '2s_10s') return 'warning';
  if (key === 'gt_10s') return 'error';
  return 'muted';
}

const latencyItems = computed<MetricBarItem[]>(() => {
  const buckets = props.callsData?.latency_buckets ?? [];
  if (buckets.length === 0) return [];
  const total = buckets.reduce((acc, b) => acc + (b.count ?? 0), 0);
  return buckets.map((b) => {
    const count = b.count ?? 0;
    const pct = total > 0 ? ((count / total) * 100).toFixed(1) : '0.0';
    return {
      key: b.key,
      label: b.label,
      subLabel: total > 0 ? `${pct}%` : undefined,
      value: count,
      valueText: `${formatNumber(count)} 次`,
      tone: latencyBucketTone(b.key),
    };
  });
});

const latencyMax = computed(() => {
  const total = (props.callsData?.latency_buckets ?? []).reduce(
    (acc, b) => acc + (b.count ?? 0),
    0,
  );
  return total > 0 ? total : 1;
});

const CAT_TONES: ChartTone[] = ['error', 'warning', 'chart-4', 'chart-2', 'chart-3', 'muted'];

const failTotal = computed(() => summary.value?.fail ?? 0);
const healedTotal = computed(() => summary.value?.healed_total ?? 0);

const donutData = computed<{
  segments: DonutSegment[];
  total: number | undefined;
  centerValue: string;
  centerLabel: string;
  centerTone: 'success' | 'error' | 'muted';
  legend: Array<{ key: string; label: string; count: number; pct: string; tone: ChartTone }>;
}>(() => {
  const s = summary.value;
  if (!s || s.total === 0) {
    return {
      segments: [],
      total: undefined,
      centerValue: '—',
      centerLabel: '暂无调用',
      centerTone: 'muted',
      legend: [],
    };
  }
  if (s.fail === 0) {
    return {
      segments: [{ key: 'ok', label: '全部成功', value: s.total, tone: 'success' }],
      total: s.total,
      centerValue: '100%',
      centerLabel: '零失败',
      centerTone: 'success',
      legend: [],
    };
  }

  const cats = props.callsData?.by_cat ?? [];
  if (cats.length === 0) {
    return {
      segments: [{ key: 'fail', label: '失败调用', value: s.fail, tone: 'error' }],
      total: s.fail,
      centerValue: formatNumber(s.fail),
      centerLabel: '失败调用',
      centerTone: 'error',
      legend: [
        {
          key: 'fail',
          label: '未分类失败',
          count: s.fail,
          pct: '100%',
          tone: 'error',
        },
      ],
    };
  }

  const top = cats.slice(0, 5);
  const restCount = cats.slice(5).reduce((acc, c) => acc + (c.count ?? 0), 0);
  const combined =
    restCount > 0 ? [...top, { cat: '其他', count: restCount }] : top;
  const denom = Math.max(
    s.fail,
    combined.reduce((acc, c) => acc + (c.count ?? 0), 0),
  );

  const segments: DonutSegment[] = combined.map((c, idx) => ({
    key: c.cat || `cat-${idx}`,
    label: c.cat || 'unknown',
    value: c.count ?? 0,
    tone: CAT_TONES[idx % CAT_TONES.length],
  }));

  const legend = segments.map((seg) => ({
    key: seg.key,
    label: seg.label,
    count: seg.value,
    pct: denom > 0 ? `${((seg.value / denom) * 100).toFixed(0)}%` : '0%',
    tone: seg.tone,
  }));

  return {
    segments,
    total: denom,
    centerValue: formatNumber(s.fail),
    centerLabel: '失败调用',
    centerTone: 'error',
    legend,
  };
});

function goCallsAudit(): void {
  navigate('audit', { auditTab: 'calls' });
}
</script>

<template>
  <div class="grid-telemetry">
    <!-- Left Main Panel (~62%): Traffic, Errors & Latency Trend -->
    <section class="panel">
      <div class="panel-head">
        <div class="flex gap-2">
          <h2>MCP 调用流量、异常与耗时趋势</h2>
          <StatusBadge>
            {{ timeWindow === '7d' ? '近 7d 按日' : '近 24h 按小时' }}
          </StatusBadge>
        </div>
        <div class="flex gap-1-5">
          <StatusBadge v-if="isPartialCoverage && coverage" tone="warning">
            部分覆盖
            <template v-if="coverage.earliest_ts">
              · 最早 {{ formatDateTime(coverage.earliest_ts) }}
            </template>
          </StatusBadge>
          <StatusBadge v-else-if="coverage?.status === 'full'" tone="success">
            完整覆盖
          </StatusBadge>
          <StatusBadge v-else-if="coverage" tone="muted">
            {{ coverage.label || '暂无日志' }}
          </StatusBadge>
        </div>
      </div>

      <div class="panel-pad">
        <NoticeBanner v-if="callsError && !callsData" tone="error">
          <span>{{ callsError }}</span>
        </NoticeBanner>
        <TrafficTrendChart
          v-else
          :points="trendPoints"
          :loading="callsLoading"
          @select-bucket="goCallsAudit"
        />
      </div>
    </section>

    <!-- Right Panel (~38%): Latency Distribution & Error/Healing Structure -->
    <section class="panel">
      <div class="panel-head">
        <h2>响应延迟分布 &amp; 错误自愈</h2>
        <button type="button" class="btn btn-sm btn-ghost" @click="goCallsAudit">
          明细 →
        </button>
      </div>

      <div class="panel-pad stack">
        <!-- Percentile Ruler -->
        <div class="latency-ruler">
          <div class="latency-ruler-item">
            <span class="latency-ruler-label">P50 中位</span>
            <span class="latency-ruler-val mono num">
              {{ summary && summary.total > 0 ? formatDurationMs(summary.p50_ms ?? summary.avg_ms) : '—' }}
            </span>
          </div>
          <div class="latency-ruler-item">
            <span class="latency-ruler-label">P95 分位</span>
            <span class="latency-ruler-val mono num">
              {{ summary && summary.total > 0 ? formatDurationMs(summary.p95_ms) : '—' }}
            </span>
          </div>
          <div class="latency-ruler-item">
            <span class="latency-ruler-label">P99 尾部</span>
            <span class="latency-ruler-val mono num">
              {{ summary && summary.total > 0 ? formatDurationMs(summary.p99_ms) : '—' }}
            </span>
          </div>
        </div>

        <!-- 4-Tier Latency Distribution -->
        <MetricBarList
          compact
          :items="latencyItems"
          :max="latencyMax"
          empty-text="当前窗口暂无延迟分布数据"
        />

        <!-- Failure Category Donut & Runtime Self-Healing -->
        <div class="border-t pt-2-5 stack-sm">
          <div class="row">
            <h3>失败分类与运行时自愈</h3>
            <StatusBadge :tone="healedTotal > 0 ? 'info' : 'muted'" num>
              自愈 {{ formatNumber(healedTotal) }} 次
            </StatusBadge>
          </div>

          <div class="donut-layout">
            <DonutGauge
              :segments="donutData.segments"
              :total="donutData.total"
              :center-value="donutData.centerValue"
              :center-label="donutData.centerLabel"
              :center-tone="donutData.centerTone"
              aria-label="失败分类占比"
            />

            <div class="donut-legend">
              <template v-if="donutData.legend.length > 0">
                <button
                  v-for="item in donutData.legend"
                  :key="item.key"
                  type="button"
                  class="donut-legend-row donut-legend-btn"
                  @click="goCallsAudit"
                >
                  <span class="donut-legend-left">
                    <span class="legend-dot" :class="`bg-${item.tone}`" aria-hidden="true" />
                    <span class="mono truncate" :title="item.label">{{ item.label }}</span>
                  </span>
                  <span class="donut-legend-right mono num">
                    <span>{{ formatNumber(item.count) }}</span>
                    <span class="subtle">{{ item.pct }}</span>
                  </span>
                </button>
              </template>
              <div v-else-if="failTotal === 0 && (summary?.total ?? 0) > 0" class="stack-xs">
                <span class="text-success text-sm font-medium">当前窗口全量调用成功</span>
                <span class="muted text-xs">
                  累计运行时自愈 {{ formatNumber(healedTotal) }} 次
                </span>
              </div>
              <div v-else class="muted text-xs">
                当前窗口暂无失败或错误分类数据
              </div>
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
