<script setup lang="ts">
import { computed } from 'vue';
import type { DonutSegment, StatusTone } from '@/types/ui';

const props = withDefaults(
  defineProps<{
    segments: DonutSegment[];
    total?: number;
    centerValue: string;
    centerLabel?: string;
    centerTone?: StatusTone;
    ariaLabel?: string;
  }>(),
  {
    total: undefined,
    centerLabel: undefined,
    centerTone: 'default',
    ariaLabel: '环形占比图',
  },
);

const CX = 60;
const CY = 60;
const RADIUS = 44;
const CIRCUMFERENCE = 2 * Math.PI * RADIUS;

interface ComputedArc {
  key: string;
  label: string;
  value: number;
  dashArray: string;
  dashOffset: number;
  strokeClass: string;
}

const arcs = computed<ComputedArc[]>(() => {
  const positive = props.segments.filter((s) => Number.isFinite(s.value) && s.value > 0);
  if (positive.length === 0) return [];

  const sum = positive.reduce((acc, s) => acc + s.value, 0);
  const denom =
    props.total !== undefined && Number.isFinite(props.total) && props.total > sum
      ? props.total
      : sum;
  if (denom <= 0) return [];

  let offset = 0;
  return positive.map((seg) => {
    const rawLen = (seg.value / denom) * CIRCUMFERENCE;
    const arcLen = Math.min(CIRCUMFERENCE - offset, Math.max(0.8, rawLen));
    const roundedLen = Math.round(arcLen * 100) / 100;
    const roundedCircum = Math.round(CIRCUMFERENCE * 100) / 100;
    const roundedOffset = Math.round(-offset * 100) / 100;
    offset += arcLen;
    return {
      key: seg.key,
      label: seg.label,
      value: seg.value,
      dashArray: `${roundedLen} ${roundedCircum}`,
      dashOffset: roundedOffset,
      strokeClass: `svg-stroke-${seg.tone}`,
    };
  });
});

const centerToneClass = computed(() => {
  if (!props.centerTone || props.centerTone === 'default') return '';
  if (props.centerTone === 'muted') return 'muted';
  return `text-${props.centerTone}`;
});
</script>

<template>
  <div class="donut-wrap">
    <svg
      class="donut-svg"
      viewBox="0 0 120 120"
      role="img"
      :aria-label="ariaLabel"
    >
      <circle
        class="svg-donut-track"
        :cx="CX"
        :cy="CY"
        :r="RADIUS"
        fill="none"
        stroke-width="11"
      />
      <circle
        v-for="arc in arcs"
        :key="arc.key"
        class="svg-donut-seg"
        :class="arc.strokeClass"
        :cx="CX"
        :cy="CY"
        :r="RADIUS"
        fill="none"
        stroke-width="11"
        :stroke-dasharray="arc.dashArray"
        :stroke-dashoffset="arc.dashOffset"
        :transform="`rotate(-90 ${CX} ${CY})`"
      >
        <title>{{ arc.label }}: {{ arc.value }}</title>
      </circle>
    </svg>
    <div class="donut-center">
      <span class="donut-center-val mono num" :class="centerToneClass">{{ centerValue }}</span>
      <span v-if="centerLabel" class="donut-center-label">{{ centerLabel }}</span>
    </div>
  </div>
</template>
