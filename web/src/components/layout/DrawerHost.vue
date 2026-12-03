<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted } from 'vue';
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
]);

const { isOpen, current, canGoBack, back, close } = useDrawer();
const { isOpen: confirmOpen, resolveConfirm } = useConfirm();

const isWideDrawer = computed(() =>
  Boolean(current.value && WIDE_DRAWER_TYPES.has(current.value.type)),
);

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
    @click="onBackdropClick"
  >
    <aside
      class="drawer"
      :class="{ 'drawer-wide': isWideDrawer }"
      role="dialog"
      aria-modal="true"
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
    </aside>
  </div>
</template>
