<script setup lang="ts">
import { computed } from 'vue';
import type { StatusTone } from '@/types/ui';

const props = withDefaults(
  defineProps<{
    tone?: StatusTone;
    pulse?: boolean;
    title?: string;
  }>(),
  {
    tone: 'muted',
    pulse: false,
    title: undefined,
  },
);

const dotClass = computed(() => {
  const toneKey = props.tone === 'default' ? 'muted' : props.tone;
  return ['dot', `dot-${toneKey}`, props.pulse ? 'dot-pulse' : ''];
});
</script>

<template>
  <span :class="dotClass" :title="title" />
</template>
