<script setup lang="ts">
import { computed } from 'vue';
import type { StackedBarSegment } from '@/types/ui';

const props = withDefaults(
  defineProps<{
    segments: StackedBarSegment[];
    total?: number;
    size?: 'sm' | 'md' | 'lg';
    ariaLabel?: string;
  }>(),
  {
    total: undefined,
    size: 'md',
    ariaLabel: '占比分布条',
  },
);

const VIEW_WIDTH = 1000;
const VIEW_HEIGHT = 10;
const GAP = 4;

interface ComputedRect {
  key: string;
  label: string;
  x: number;
  width: number;
  fillClass: string;
}

const rects = computed<ComputedRect[]>(() => {
  const positive = props.segments.filter((s) => Number.isFinite(s.value) && s.value > 0);
  if (positive.length === 0) return [];
  const sum = positive.reduce((acc, s) => acc + s.value, 0);
  const denom = props.total && props.total > sum ? props.total : sum;
  if (denom <= 0) return [];

  const totalGap = GAP * Math.max(0, positive.length - 1);
  const usable = Math.max(0, VIEW_WIDTH - totalGap);
  let cursor = 0;

  return positive.map((seg, idx) => {
    const rawW = (seg.value / denom) * usable;
    const width = Math.max(4, Math.min(rawW, VIEW_WIDTH - cursor));
    const x = cursor;
    cursor += width + (idx < positive.length - 1 ? GAP : 0);
    return {
      key: seg.key,
      label: seg.label,
      x: Math.round(x * 10) / 10,
      width: Math.round(width * 10) / 10,
      fillClass: `svg-fill-${seg.tone}`,
    };
  });
});

const heightClass = computed(() => {
  if (props.size === 'sm') return 'stacked-bar-h-sm';
  if (props.size === 'lg') return 'stacked-bar-h-lg';
  return 'stacked-bar-h-md';
});
</script>

<template>
  <svg
    class="stacked-bar-svg"
    :class="heightClass"
    :viewBox="`0 0 ${VIEW_WIDTH} ${VIEW_HEIGHT}`"
    preserveAspectRatio="none"
    role="img"
    :aria-label="ariaLabel"
  >
    <rect
      v-for="r in rects"
      :key="r.key"
      :x="r.x"
      y="0"
      :width="r.width"
      :height="VIEW_HEIGHT"
      :class="r.fillClass"
    >
      <title>{{ r.label }}</title>
    </rect>
  </svg>
</template>
