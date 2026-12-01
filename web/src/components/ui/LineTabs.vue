<script setup lang="ts" generic="T extends string">
import type { LineTabItem } from '@/types/ui';
import StatusBadge from './StatusBadge.vue';

withDefaults(
  defineProps<{
    modelValue: T;
    tabs: LineTabItem<T>[];
    bare?: boolean;
  }>(),
  {
    bare: false,
  },
);

const emit = defineEmits<{
  (e: 'update:modelValue', value: T): void;
}>();
</script>

<template>
  <div class="tabs-line" :class="{ 'tabs-line-bare': bare }" role="tablist">
    <button
      v-for="tab in tabs"
      :key="tab.value"
      type="button"
      role="tab"
      :aria-selected="modelValue === tab.value"
      class="tab-line-btn"
      :class="{ active: modelValue === tab.value }"
      @click="emit('update:modelValue', tab.value)"
    >
      <span>{{ tab.label }}</span>
      <StatusBadge
        v-if="tab.badge !== undefined"
        :tone="tab.badgeTone ?? 'default'"
        num
      >
        {{ tab.badge }}
      </StatusBadge>
    </button>
  </div>
</template>
