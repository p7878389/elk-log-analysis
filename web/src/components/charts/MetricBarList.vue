<script setup lang="ts">
import { computed } from 'vue';
import type { MetricBarItem } from '@/types/ui';
import StatusBadge from '@/components/ui/StatusBadge.vue';

const props = withDefaults(
  defineProps<{
    items: MetricBarItem[];
    max?: number;
    emptyText?: string;
    compact?: boolean;
  }>(),
  {
    max: undefined,
    emptyText: '暂无排行数据',
    compact: false,
  },
);

const emit = defineEmits<{
  (e: 'select', item: MetricBarItem): void;
}>();

const VIEW_W = 1000;
const VIEW_H = 5;

const denominator = computed(() => {
  if (props.max !== undefined && Number.isFinite(props.max) && props.max > 0) {
    return props.max;
  }
  const highest = props.items.reduce(
    (acc, item) => Math.max(acc, Number.isFinite(item.value) ? item.value : 0),
    0,
  );
  return highest > 0 ? highest : 1;
});

function computeBarWidth(value: number): number {
  if (!Number.isFinite(value) || value <= 0) return 0;
  const ratio = Math.min(1, value / denominator.value);
  return Math.max(4, Math.round(ratio * VIEW_W * 10) / 10);
}
</script>

<template>
  <div v-if="items.length === 0" class="empty-state" :class="{ 'empty-state-compact': compact }">
    <span>{{ emptyText }}</span>
  </div>
  <div v-else class="metric-bar-list" :class="{ 'is-compact': compact }">
    <component
      :is="item.clickable ? 'button' : 'div'"
      v-for="item in items"
      :key="item.key"
      :type="item.clickable ? 'button' : undefined"
      class="metric-bar-item"
      :class="{ clickable: item.clickable }"
      @click="item.clickable ? emit('select', item) : undefined"
    >
      <div class="metric-bar-row">
        <div class="metric-bar-left">
          <span class="metric-bar-label truncate" :title="item.label">{{ item.label }}</span>
          <span v-if="item.subLabel" class="metric-bar-sub truncate muted">{{ item.subLabel }}</span>
        </div>
        <div class="metric-bar-right">
          <span
            v-if="item.failCount && item.failCount > 0"
            class="metric-bar-fail text-error mono num"
          >
            {{ item.failCount }} 失败
          </span>
          <StatusBadge v-if="item.badge" :tone="item.badgeTone ?? 'default'" num>
            {{ item.badge }}
          </StatusBadge>
          <span class="metric-bar-val mono num">{{ item.valueText }}</span>
        </div>
      </div>
      <svg
        class="metric-bar-svg"
        :viewBox="`0 0 ${VIEW_W} ${VIEW_H}`"
        preserveAspectRatio="none"
        aria-hidden="true"
      >
        <rect
          v-if="computeBarWidth(item.value) > 0"
          x="0"
          y="0"
          :width="computeBarWidth(item.value)"
          :height="VIEW_H"
          rx="2.5"
          :class="`svg-fill-${item.tone ?? 'chart-1'}`"
        />
      </svg>
    </component>
  </div>
</template>
