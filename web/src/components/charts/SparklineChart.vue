<script setup lang="ts">
import { computed } from 'vue';
import type { ChartTone } from '@/types/ui';

const props = withDefaults(
  defineProps<{
    values: number[];
    tone?: ChartTone;
    ariaLabel?: string;
  }>(),
  {
    tone: 'chart-1',
    ariaLabel: '趋势微图',
  },
);

const VIEW_W = 120;
const VIEW_H = 30;
const PAD_Y = 3;
const BASE_Y = VIEW_H - 1;

const cleanValues = computed(() =>
  props.values.filter((v) => Number.isFinite(v)).map((v) => Math.max(0, v)),
);

const isFlatZero = computed(
  () => cleanValues.value.length === 0 || cleanValues.value.every((v) => v === 0),
);

interface SparkGeometry {
  linePoints: string;
  areaPath: string;
}

const geometry = computed<SparkGeometry>(() => {
  const vals = cleanValues.value;
  if (vals.length === 0 || isFlatZero.value) {
    return { linePoints: '', areaPath: '' };
  }

  // Expand a single non-zero point into a calm horizontal line across the chart.
  const series = vals.length === 1 ? [vals[0], vals[0]] : vals;
  const min = Math.min(...series);
  const max = Math.max(...series);
  const span = max - min;
  const usableH = VIEW_H - PAD_Y * 2;
  const midY = VIEW_H / 2;

  const coords = series.map((val, idx) => {
    const x = Math.round(((idx / (series.length - 1)) * VIEW_W) * 100) / 100;
    const y =
      span <= 0
        ? midY
        : Math.round((PAD_Y + usableH - ((val - min) / span) * usableH) * 100) / 100;
    return { x, y };
  });

  const linePoints = coords.map((pt) => `${pt.x},${pt.y}`).join(' ');
  const first = coords[0];
  const last = coords[coords.length - 1];
  const pathSegs = coords.map((pt, idx) => `${idx === 0 ? 'M' : 'L'} ${pt.x} ${pt.y}`).join(' ');
  const areaPath = `${pathSegs} L ${last.x} ${BASE_Y} L ${first.x} ${BASE_Y} Z`;

  return { linePoints, areaPath };
});

const strokeClass = computed(() => `svg-stroke-${props.tone}`);
const areaClass = computed(() => `svg-area-${props.tone}`);
</script>

<template>
  <svg
    class="sparkline-svg"
    :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
    preserveAspectRatio="none"
    role="img"
    :aria-label="ariaLabel"
  >
    <line
      v-if="isFlatZero"
      x1="1"
      y1="26"
      x2="119"
      y2="26"
      class="svg-spark-baseline"
      vector-effect="non-scaling-stroke"
    />
    <template v-else>
      <path :d="geometry.areaPath" class="sparkline-area" :class="areaClass" />
      <polyline
        :points="geometry.linePoints"
        class="sparkline-line"
        :class="strokeClass"
        fill="none"
        vector-effect="non-scaling-stroke"
      />
    </template>
  </svg>
</template>
