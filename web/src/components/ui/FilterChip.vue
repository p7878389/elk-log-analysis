<script setup lang="ts">
withDefaults(
  defineProps<{
    active?: boolean;
    mono?: boolean;
  }>(),
  {
    active: false,
    mono: false,
  },
);

const emit = defineEmits<{
  (e: 'click'): void;
}>();
</script>

<template>
  <button
    type="button"
    class="chip"
    :class="{ active, mono }"
    :aria-pressed="active"
    @click="emit('click')"
  >
    <slot />
  </button>
</template>
