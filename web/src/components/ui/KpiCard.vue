<script setup lang="ts">
import type { StatusTone } from '@/types/ui';
import StatusDot from './StatusDot.vue';

withDefaults(
  defineProps<{
    label: string;
    value: string | number;
    unit?: string;
    sub?: string;
    dotTone?: StatusTone;
    rightMeta?: string;
    valueTone?: 'default' | 'success' | 'warning' | 'error' | 'info';
    clickable?: boolean;
  }>(),
  {
    unit: undefined,
    sub: undefined,
    dotTone: undefined,
    rightMeta: undefined,
    valueTone: 'default',
    clickable: false,
  },
);

const emit = defineEmits<{
  (e: 'click'): void;
}>();
</script>

<template>
  <component
    :is="clickable ? 'button' : 'div'"
    :type="clickable ? 'button' : undefined"
    class="kpi-card"
    :class="{ 'kpi-clickable': clickable }"
    @click="clickable ? emit('click') : undefined"
  >
    <div class="kpi-label">
      <span>{{ label }}</span>
      <slot name="label-right">
        <StatusDot v-if="dotTone" :tone="dotTone" />
        <span v-else-if="rightMeta" class="subtle mono num">{{ rightMeta }}</span>
      </slot>
    </div>
    <div
      class="kpi-val num"
      :class="valueTone !== 'default' ? `text-${valueTone}` : ''"
    >
      <slot name="value">
        {{ value }}
        <span v-if="unit" class="kpi-val-unit">{{ unit }}</span>
      </slot>
    </div>
    <div v-if="sub || $slots.sub" class="kpi-sub">
      <slot name="sub">{{ sub }}</slot>
    </div>
  </component>
</template>
