<script setup lang="ts">
import type { KeyValueItem } from '@/types/ui';

defineProps<{
  items: KeyValueItem[];
}>();
</script>

<template>
  <div class="kv-grid">
    <template v-for="(item, idx) in items" :key="idx">
      <span class="kv-k">{{ item.label }}</span>
      <span
        class="kv-v"
        :class="{
          mono: item.mono,
          num: item.num,
        }"
      >
        {{ item.value }}
      </span>
    </template>
  </div>
</template>
