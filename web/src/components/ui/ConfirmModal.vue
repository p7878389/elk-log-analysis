<script setup lang="ts">
import { nextTick, ref, watch } from 'vue';
import { useConfirm } from '@/composables/useConfirm';

const { isOpen, options, resolveConfirm } = useConfirm();

const cancelBtnRef = ref<HTMLButtonElement | null>(null);
const confirmBtnRef = ref<HTMLButtonElement | null>(null);
let lastFocusedEl: HTMLElement | null = null;

watch(isOpen, async (open) => {
  if (typeof document === 'undefined') return;
  if (open) {
    lastFocusedEl =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    await nextTick();
    const target = options.value.danger ? cancelBtnRef.value : confirmBtnRef.value;
    target?.focus();
  } else if (lastFocusedEl) {
    const prev = lastFocusedEl;
    lastFocusedEl = null;
    if (prev.isConnected) {
      prev.focus();
    }
  }
});

function onBackdropClick(e: MouseEvent): void {
  if (e.target === e.currentTarget) {
    resolveConfirm(false);
  }
}
</script>

<template>
  <div
    class="modal-backdrop"
    :class="{ open: isOpen }"
    :aria-hidden="!isOpen"
    :inert="!isOpen"
    @click="onBackdropClick"
  >
    <div class="modal" role="alertdialog" aria-modal="true" :aria-label="options.title">
      <div class="modal-head">
        <h2 class="modal-title">{{ options.title }}</h2>
        <button
          type="button"
          class="btn btn-sm btn-icon btn-ghost"
          aria-label="关闭"
          @click="resolveConfirm(false)"
        >
          ✕
        </button>
      </div>
      <div class="modal-body">
        <p class="muted modal-desc">{{ options.desc }}</p>
        <div v-if="options.note" class="notice notice-warn">
          <span>{{ options.note }}</span>
        </div>
      </div>
      <div class="modal-foot">
        <button
          ref="cancelBtnRef"
          type="button"
          class="btn"
          @click="resolveConfirm(false)"
        >
          {{ options.cancelText || '取消' }}
        </button>
        <button
          ref="confirmBtnRef"
          type="button"
          class="btn"
          :class="options.danger ? 'btn-danger' : 'btn-primary'"
          data-testid="modal-confirm-btn"
          @click="resolveConfirm(true)"
        >
          {{ options.confirmText || '确认' }}
        </button>
      </div>
    </div>
  </div>
</template>
