<script setup lang="ts" generic="T extends string">
import type { SegmentedOption } from '@/types/ui';

defineProps<{
  modelValue: T;
  options: SegmentedOption<T>[];
  compact?: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:modelValue', value: T): void;
}>();
</script>

<template>
  <div class="segmented" :class="{ 'segmented-compact': compact }" role="tablist">
    <button
      v-for="opt in options"
      :key="opt.value"
      type="button"
      role="tab"
      :aria-selected="modelValue === opt.value"
      class="seg-btn"
      :class="{ active: modelValue === opt.value }"
      @click="emit('update:modelValue', opt.value)"
    >
      <span>{{ opt.label }}</span>
      <span v-if="opt.badge !== undefined" class="badge num">{{ opt.badge }}</span>
    </button>
  </div>
</template>
