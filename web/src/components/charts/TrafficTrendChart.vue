<script setup lang="ts">
import { computed, ref } from 'vue';
import type { TrendChartPoint } from '@/types/ui';

const props = withDefaults(
  defineProps<{
    points: TrendChartPoint[];
    loading?: boolean;
    emptyText?: string;
  }>(),
  {
    loading: false,
    emptyText: '当前时间窗口暂无请求趋势数据',
  },
);

const emit = defineEmits<{
  (e: 'select-bucket', bucket: string): void;
}>();

const VIEW_W = 760;
const VIEW_H = 220;
const PAD_LEFT = 46;
const PAD_RIGHT = 48;
const PAD_TOP = 14;
const PAD_BOTTOM = 28;
const PLOT_W = VIEW_W - PAD_LEFT - PAD_RIGHT;
const PLOT_H = VIEW_H - PAD_TOP - PAD_BOTTOM;
const BASE_Y = PAD_TOP + PLOT_H;

const hoveredIdx = ref<number | null>(null);

function niceCeil(raw: number, minTop: number): number {
  const safe = Number.isFinite(raw) && raw > 0 ? raw : 0;
  if (safe <= minTop) return minTop;
  const magnitude = Math.pow(10, Math.floor(Math.log10(safe)));
  const norm = safe / magnitude;
  let step = 1;
  if (norm <= 1.2) step = 1.2;
  else if (norm <= 1.5) step = 1.5;
  else if (norm <= 2) step = 2;
  else if (norm <= 3) step = 3;
  else if (norm <= 5) step = 5;
  else if (norm <= 7.5) step = 7.5;
  else step = 10;
  return Math.max(minTop, Math.ceil(step * magnitude));
}

function formatBucketLabel(bucket: string, verbose = false): string {
  const trimmed = bucket.trim();
  // Match YYYY-MM-DDTHH:MM(:SS)... or YYYY-MM-DD HH:MM
  const dtMatch = trimmed.match(/^\d{4}-(\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  if (dtMatch) {
    return verbose ? `${dtMatch[1]} ${dtMatch[2]}` : dtMatch[2];
  }
  // Match MM-DD HH:MM (returned by backend hourly buckets)
  const shortDtMatch = trimmed.match(/^(\d{2}-\d{2})[T\s](\d{2}:\d{2})/);
  if (shortDtMatch) {
    return verbose ? `${shortDtMatch[1]} ${shortDtMatch[2]}` : shortDtMatch[2];
  }
  const dateMatch = trimmed.match(/^\d{4}-(\d{2}-\d{2})$/);
  if (dateMatch) {
    return dateMatch[1];
  }
  return trimmed;
}

const hasMultipleDays = computed(() => {
  const days = new Set<string>();
  for (const pt of props.points) {
    const trimmed = pt.bucket.trim();
    const m = trimmed.match(/^(\d{4}-\d{2}-\d{2})/) || trimmed.match(/^(\d{2}-\d{2})\s/);
    if (m) days.add(m[1]);
  }
  return days.size > 1;
});

const maxCount = computed(() => {
  const rawMax = props.points.reduce((acc, p) => {
    const total = Number.isFinite(p.total) ? p.total : 0;
    const stacked = (Number.isFinite(p.ok) ? p.ok : 0) + (Number.isFinite(p.fail) ? p.fail : 0);
    return Math.max(acc, total, stacked);
  }, 0);
  return niceCeil(rawMax, 3);
});

const maxMs = computed(() => {
  const rawMax = props.points.reduce(
    (acc, p) => Math.max(acc, Number.isFinite(p.avgMs) ? p.avgMs : 0),
    0,
  );
  return niceCeil(rawMax, 30);
});

interface GridTick {
  key: string;
  y: number;
  countLabel: string;
  msLabel: string;
}

const gridTicks = computed<GridTick[]>(() => {
  const ratios = [0, 1 / 3, 2 / 3, 1];
  return ratios.map((ratio, idx) => {
    const y = Math.round((BASE_Y - ratio * PLOT_H) * 100) / 100;
    return {
      key: `tick-${idx}`,
      y,
      countLabel: String(Math.round(maxCount.value * ratio)),
      msLabel: `${Math.round(maxMs.value * ratio)}ms`,
    };
  });
});

interface RenderedBar {
  idx: number;
  bucket: string;
  slotX: number;
  slotW: number;
  barX: number;
  barW: number;
  centerX: number;
  okY: number;
  okH: number;
  failY: number;
  failH: number;
  msY: number;
  total: number;
  ok: number;
  fail: number;
  avgMs: number;
  ariaLabel: string;
}

const bars = computed<RenderedBar[]>(() => {
  const n = props.points.length;
  if (n === 0) return [];
  const slotW = PLOT_W / n;
  const barW = Math.min(28, Math.max(4, slotW * 0.56));
  const mc = maxCount.value;
  const mm = maxMs.value;

  return props.points.map((pt, idx) => {
    const ok = Number.isFinite(pt.ok) ? Math.max(0, pt.ok) : 0;
    const fail = Number.isFinite(pt.fail) ? Math.max(0, pt.fail) : 0;
    const total = Number.isFinite(pt.total) ? Math.max(0, pt.total) : ok + fail;
    const avgMs = Number.isFinite(pt.avgMs) ? Math.max(0, pt.avgMs) : 0;

    let failH = fail > 0 ? Math.max(2, (fail / mc) * PLOT_H) : 0;
    let okH = ok > 0 ? Math.max(2, (ok / mc) * PLOT_H) : 0;
    if (okH + failH > PLOT_H) {
      if (failH >= PLOT_H) {
        failH = PLOT_H;
        okH = 0;
      } else {
        okH = Math.max(0, PLOT_H - failH);
      }
    }

    const okY = Math.round((BASE_Y - okH) * 100) / 100;
    const failY = Math.round((BASE_Y - okH - failH) * 100) / 100;
    const msY = Math.round((BASE_Y - Math.min(1, avgMs / mm) * PLOT_H) * 100) / 100;

    const slotX = Math.round((PAD_LEFT + idx * slotW) * 100) / 100;
    const barX = Math.round((slotX + (slotW - barW) / 2) * 100) / 100;
    const centerX = Math.round((slotX + slotW / 2) * 100) / 100;

    const label = formatBucketLabel(pt.bucket, true);
    return {
      idx,
      bucket: pt.bucket,
      slotX,
      slotW: Math.round(slotW * 100) / 100,
      barX,
      barW: Math.round(barW * 100) / 100,
      centerX,
      okY,
      okH: Math.round(okH * 100) / 100,
      failY,
      failH: Math.round(failH * 100) / 100,
      msY,
      total,
      ok,
      fail,
      avgMs,
      ariaLabel: `${label}：总量 ${total}，成功 ${ok}，失败 ${fail}，平均耗时 ${Math.round(avgMs)} 毫秒`,
    };
  });
});

const avgMsPath = computed(() => {
  if (bars.value.length === 0) return '';
  return bars.value
    .map((b, idx) => `${idx === 0 ? 'M' : 'L'} ${b.centerX} ${b.msY}`)
    .join(' ');
});

interface XAxisTick {
  idx: number;
  x: number;
  label: string;
}

const xAxisTicks = computed<XAxisTick[]>(() => {
  const list = bars.value;
  const n = list.length;
  if (n === 0) return [];
  const maxLabels = 7;
  const step = n <= maxLabels ? 1 : Math.ceil((n - 1) / (maxLabels - 1));
  const indices: number[] = [];
  for (let i = 0; i < n; i += step) {
    indices.push(i);
  }
  const last = n - 1;
  if (indices[indices.length - 1] !== last) {
    // Drop the previous label if too close to the final label to avoid overlap.
    if (indices.length > 1 && last - indices[indices.length - 1] < Math.max(1, Math.floor(step / 2))) {
      indices.pop();
    }
    indices.push(last);
  }

  return indices.map((idx) => {
    const bar = list[idx];
    const verbose = hasMultipleDays.value && bar.bucket.includes('00:00');
    return {
      idx,
      x: bar.centerX,
      label: formatBucketLabel(bar.bucket, verbose),
    };
  });
});

const activeBar = computed(() => {
  if (hoveredIdx.value === null) return null;
  return bars.value[hoveredIdx.value] ?? null;
});

const peakBar = computed(() => {
  if (bars.value.length === 0) return null;
  let best = bars.value[0];
  for (const bar of bars.value) {
    if (bar.total > best.total) best = bar;
  }
  return best.total > 0 ? best : null;
});

function onLeaveBucket(idx: number) {
  if (hoveredIdx.value === idx) {
    hoveredIdx.value = null;
  }
}
</script>

<template>
  <div class="trend-chart">
    <div class="chart-readout-bar">
      <div class="chart-readout-legend">
        <span class="chart-readout-item">
          <span class="legend-dot bg-chart-1" aria-hidden="true" />
          <span>成功请求</span>
        </span>
        <span class="chart-readout-item">
          <span class="legend-dot bg-error" aria-hidden="true" />
          <span>失败请求</span>
        </span>
        <span class="chart-readout-item">
          <span class="legend-dot bg-chart-4" aria-hidden="true" />
          <span>平均耗时</span>
        </span>
      </div>

      <div class="chart-readout-chip mono num" aria-live="polite">
        <template v-if="activeBar">
          <span>{{ formatBucketLabel(activeBar.bucket, true) }}</span>
          <span class="subtle">·</span>
          <span>总量 {{ activeBar.total }}</span>
          <span class="subtle">·</span>
          <span :class="activeBar.fail > 0 ? 'text-error' : 'muted'">失败 {{ activeBar.fail }}</span>
          <span class="subtle">·</span>
          <span>{{ Math.round(activeBar.avgMs) }} ms</span>
        </template>
        <template v-else-if="peakBar">
          <span class="muted">峰值 {{ formatBucketLabel(peakBar.bucket, true) }}</span>
          <span class="subtle">·</span>
          <span>{{ peakBar.total }} 次</span>
          <span class="subtle">·</span>
          <span class="muted">悬停柱体查看时段明细，点击异常柱可跳审计</span>
        </template>
        <template v-else>
          <span class="muted">悬停柱体查看时段明细，点击异常柱可跳审计</span>
        </template>
      </div>
    </div>

    <div v-if="points.length === 0" class="empty-state">
      <span>{{ loading ? '正在加载请求趋势...' : emptyText }}</span>
    </div>

    <svg
      v-else
      class="trend-svg"
      :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
      role="img"
      aria-label="请求量与平均耗时趋势图"
    >
      <!-- Horizontal grid lines and left/right axis ticks -->
      <g v-for="tick in gridTicks" :key="tick.key">
        <line
          :x1="PAD_LEFT"
          :y1="tick.y"
          :x2="VIEW_W - PAD_RIGHT"
          :y2="tick.y"
          class="svg-grid-line"
        />
        <text
          :x="PAD_LEFT - 8"
          :y="tick.y"
          text-anchor="end"
          dominant-baseline="middle"
          class="svg-axis-label mono num"
        >
          {{ tick.countLabel }}
        </text>
        <text
          :x="VIEW_W - PAD_RIGHT + 8"
          :y="tick.y"
          text-anchor="start"
          dominant-baseline="middle"
          class="svg-axis-label mono num"
        >
          {{ tick.msLabel }}
        </text>
      </g>

      <!-- Hovered column highlight -->
      <rect
        v-if="activeBar"
        :x="activeBar.slotX"
        :y="PAD_TOP"
        :width="activeBar.slotW"
        :height="PLOT_H"
        rx="4"
        class="svg-bar-hover-bg"
      />

      <!-- Stacked bars (ok bottom, fail top) -->
      <g v-for="bar in bars" :key="`bar-${bar.idx}`">
        <rect
          v-if="bar.okH > 0"
          :x="bar.barX"
          :y="bar.okY"
          :width="bar.barW"
          :height="bar.okH"
          rx="1.5"
          class="svg-fill-chart-1"
        />
        <rect
          v-if="bar.failH > 0"
          :x="bar.barX"
          :y="bar.failY"
          :width="bar.barW"
          :height="bar.failH"
          rx="1.5"
          class="svg-fill-error"
        />
      </g>

      <!-- Average latency line & markers -->
      <path
        v-if="avgMsPath"
        :d="avgMsPath"
        class="svg-stroke-chart-4 trend-avg-line"
        fill="none"
      />
      <circle
        v-for="bar in bars"
        :key="`dot-${bar.idx}`"
        :cx="bar.centerX"
        :cy="bar.msY"
        :r="hoveredIdx === bar.idx ? 4.5 : 2.5"
        class="svg-fill-chart-4 trend-avg-dot"
        :class="{ 'is-active': hoveredIdx === bar.idx }"
      />

      <!-- X-axis smart sampled labels -->
      <text
        v-for="xt in xAxisTicks"
        :key="`xt-${xt.idx}`"
        :x="xt.x"
        :y="VIEW_H - 8"
        text-anchor="middle"
        class="svg-axis-label mono num"
      >
        {{ xt.label }}
      </text>

      <!-- Full-column interactive hit rects -->
      <rect
        v-for="bar in bars"
        :key="`hit-${bar.idx}`"
        :x="bar.slotX"
        :y="PAD_TOP"
        :width="bar.slotW"
        :height="PLOT_H"
        class="trend-hit-rect"
        tabindex="0"
        role="button"
        :aria-label="bar.ariaLabel"
        @mouseenter="hoveredIdx = bar.idx"
        @mouseleave="onLeaveBucket(bar.idx)"
        @focus="hoveredIdx = bar.idx"
        @blur="onLeaveBucket(bar.idx)"
        @click="emit('select-bucket', bar.bucket)"
        @keydown.enter.prevent="emit('select-bucket', bar.bucket)"
        @keydown.space.prevent="emit('select-bucket', bar.bucket)"
      />
    </svg>
  </div>
</template>
