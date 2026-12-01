<script setup lang="ts">
import { useToast } from '@/composables/useToast';

const { toastState } = useToast();
</script>

<template>
  <div
    class="toast"
    :class="{
      show: toastState.visible,
      'toast-error': toastState.tone === 'error',
    }"
    role="status"
    aria-live="polite"
  >
    <span class="toast-text">{{ toastState.message }}</span>
  </div>
</template>
