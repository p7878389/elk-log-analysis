<script setup lang="ts">
withDefaults(
  defineProps<{
    open?: boolean;
    embedded?: boolean;
    title: string;
    canGoBack?: boolean;
  }>(),
  {
    open: true,
    embedded: false,
    canGoBack: false,
  },
);

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

function onBackdropClick(e: MouseEvent): void {
  if (e.target === e.currentTarget) {
    emit('close');
  }
}
</script>

<template>
  <template v-if="embedded">
    <div class="drawer-head">
      <div class="flex-nowrap min-w-0">
        <button
          v-if="canGoBack"
          type="button"
          class="btn btn-sm btn-ghost"
          @click="emit('back')"
        >
          ← 返回
        </button>
        <h2 class="truncate">{{ title }}</h2>
      </div>
      <button
        type="button"
        class="btn btn-sm btn-icon btn-ghost"
        aria-label="关闭"
        @click="emit('close')"
      >
        ✕
      </button>
    </div>
    <div class="drawer-body">
      <slot />
    </div>
    <div v-if="$slots.footer" class="drawer-foot">
      <slot name="footer" />
    </div>
  </template>

  <div
    v-else
    class="drawer-backdrop"
    :class="{ open }"
    :aria-hidden="!open"
    :inert="!open"
    @click="onBackdropClick"
  >
    <aside class="drawer" role="dialog" aria-modal="true" :aria-label="title">
      <div class="drawer-head">
        <div class="flex-nowrap min-w-0">
          <button
            v-if="canGoBack"
            type="button"
            class="btn btn-sm btn-ghost"
            @click="emit('back')"
          >
            ← 返回
          </button>
          <h2 class="truncate">{{ title }}</h2>
        </div>
        <button
          type="button"
          class="btn btn-sm btn-icon btn-ghost"
          aria-label="关闭"
          @click="emit('close')"
        >
          ✕
        </button>
      </div>
      <div class="drawer-body">
        <slot />
      </div>
      <div v-if="$slots.footer" class="drawer-foot">
        <slot name="footer" />
      </div>
    </aside>
  </div>
</template>
