<script setup lang="ts">
import { computed } from 'vue';
import type { StatusTone } from '@/types/ui';
import StatusDot from './StatusDot.vue';

const props = withDefaults(
  defineProps<{
    tone?: StatusTone;
    dot?: boolean;
    pulse?: boolean;
    mono?: boolean;
    num?: boolean;
  }>(),
  {
    tone: 'default',
    dot: false,
    pulse: false,
    mono: false,
    num: false,
  },
);

const badgeClass = computed(() => [
  'badge',
  props.tone !== 'default' && props.tone !== 'muted' ? `badge-${props.tone}` : '',
  props.mono ? 'mono' : '',
  props.num ? 'num' : '',
]);
</script>

<template>
  <span :class="badgeClass">
    <StatusDot v-if="dot" :tone="tone" :pulse="pulse" />
    <slot />
  </span>
</template>
