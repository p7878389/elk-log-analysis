<script setup lang="ts">
import { useConfirm } from '@/composables/useConfirm';

const { isOpen, options, resolveConfirm } = useConfirm();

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
          type="button"
          class="btn"
          @click="resolveConfirm(false)"
        >
          {{ options.cancelText || '取消' }}
        </button>
        <button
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
