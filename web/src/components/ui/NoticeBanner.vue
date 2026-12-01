<script setup lang="ts">
import { computed } from 'vue';

const props = withDefaults(
  defineProps<{
    tone?: 'default' | 'warn' | 'error' | 'info' | 'success';
  }>(),
  {
    tone: 'default',
  },
);

const bannerClass = computed(() => [
  'notice',
  props.tone !== 'default' ? `notice-${props.tone}` : '',
]);
</script>

<template>
  <div :class="bannerClass">
    <div class="flex-1 min-w-0">
      <slot />
    </div>
    <div v-if="$slots.actions" class="flex shrink-0">
      <slot name="actions" />
    </div>
  </div>
</template>
