<script setup lang="ts">
import { computed, nextTick, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { useConfirm } from '@/composables/useConfirm';
import { useDrawer } from '@/composables/useDrawer';
import { CallDetailDrawer } from '@/views/audit';
import { CloneDrawer, GcDrawer } from '@/views/storage';
import {
  EnvFormDrawer,
  GitLabSourceDrawer,
  MemberFormDrawer,
  MemberTokenDrawer,
  TokenRevealDrawer,
} from '@/views/system';
import { PrepareDrawer } from '@/views/workbench';
import ChangePasswordDrawer from './ChangePasswordDrawer.vue';
import QuickGuideDrawer from './QuickGuideDrawer.vue';
import TaskDetailDrawer from './TaskDetailDrawer.vue';
import TasksDrawer from './TasksDrawer.vue';

const WIDE_DRAWER_TYPES = new Set([
  'member-token',
  'call-detail',
  'tasks',
  'task-detail',
  'gc',
  'token-reveal',
  'env-form',
  'quick-guide',
]);

const { isOpen, current, canGoBack, back, close } = useDrawer();
const { isOpen: confirmOpen, resolveConfirm } = useConfirm();

const isWideDrawer = computed(() =>
  Boolean(current.value && WIDE_DRAWER_TYPES.has(current.value.type)),
);

const drawerRef = ref<HTMLElement | null>(null);
let lastFocusedEl: HTMLElement | null = null;

watch(isOpen, async (open) => {
  if (typeof document === 'undefined') return;
  if (open) {
    lastFocusedEl =
      document.activeElement instanceof HTMLElement ? document.activeElement : null;
    await nextTick();
    if (drawerRef.value && !drawerRef.value.contains(document.activeElement)) {
      drawerRef.value.focus();
    }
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
    close();
  }
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key !== 'Escape') return;
  if (confirmOpen.value) {
    resolveConfirm(false);
    return;
  }
  if (isOpen.value) {
    close();
  }
}

onMounted(() => {
  document.addEventListener('keydown', onKeydown);
});

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <div
    id="drawer-backdrop"
    class="drawer-backdrop"
    :class="{ open: isOpen }"
    :aria-hidden="!isOpen"
    :inert="!isOpen"
    @click="onBackdropClick"
  >
    <aside
      ref="drawerRef"
      class="drawer"
      :class="{ 'drawer-wide': isWideDrawer }"
      role="dialog"
      aria-modal="true"
      aria-label="详情操作抽屉"
      tabindex="-1"
    >
      <TasksDrawer
        v-if="current?.type === 'tasks'"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <TaskDetailDrawer
        v-else-if="current?.type === 'task-detail'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <GcDrawer
        v-else-if="current?.type === 'gc'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <CallDetailDrawer
        v-else-if="current?.type === 'call-detail'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <MemberFormDrawer
        v-else-if="current?.type === 'member-form'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <MemberTokenDrawer
        v-else-if="current?.type === 'member-token'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <GitLabSourceDrawer
        v-else-if="current?.type === 'gitlab-source'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <EnvFormDrawer
        v-else-if="current?.type === 'env-form'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <TokenRevealDrawer
        v-else-if="current?.type === 'token-reveal'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <CloneDrawer
        v-else-if="current?.type === 'clone'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <PrepareDrawer
        v-else-if="current?.type === 'prepare'"
        :payload="current.data"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <ChangePasswordDrawer
        v-else-if="current?.type === 'change-password'"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
      <QuickGuideDrawer
        v-else-if="current?.type === 'quick-guide'"
        :can-go-back="canGoBack"
        @close="close"
        @back="back"
      />
    </aside>
  </div>
</template>
