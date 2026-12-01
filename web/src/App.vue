<script setup lang="ts">
import { onBeforeUnmount, onMounted, watch } from 'vue';
import AppShell from '@/components/layout/AppShell.vue';
import DrawerHost from '@/components/layout/DrawerHost.vue';
import LoginView from '@/components/layout/LoginView.vue';
import ConfirmModal from '@/components/ui/ConfirmModal.vue';
import ToastHost from '@/components/ui/ToastHost.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useTheme } from '@/composables/useTheme';
import { AuditView } from '@/views/audit';
import { OverviewView } from '@/views/overview';
import { StorageView } from '@/views/storage';
import { SystemView } from '@/views/system';
import { WorkbenchView } from '@/views/workbench';

const { authenticated, checking, restoreError, restoreSession } = useAuth();
const { currentPage } = useNav();
const { fetchTasks, resetTasks, stopPolling } = useTasks();
const { close: closeDrawer } = useDrawer();

// Ensure initial theme attribute is applied on html element
useTheme();

watch(authenticated, (isAuthed) => {
  if (isAuthed) {
    void fetchTasks(true).catch(() => undefined);
  } else {
    closeDrawer();
    resetTasks();
  }
});

onMounted(restoreSession);

onBeforeUnmount(() => {
  stopPolling();
});
</script>

<template>
  <LoginView v-if="!authenticated && !checking && !restoreError" />

  <section v-else-if="!authenticated" class="login-screen">
    <div class="login-box">
      <div class="flex gap-2-5">
        <div class="brand-mark brand-mark-lg">E</div>
        <span class="brand-name brand-name-lg">elk-mcp</span>
      </div>
      <p v-if="restoreError && !checking" role="alert">{{ restoreError }}</p>
      <button v-if="restoreError && !checking" class="btn" @click="restoreSession">重试</button>
      <p v-else class="muted">正在恢复管理员会话...</p>
    </div>
  </section>

  <AppShell v-else>
    <OverviewView v-if="currentPage === 'overview'" />
    <WorkbenchView v-else-if="currentPage === 'workbench'" />
    <StorageView v-else-if="currentPage === 'storage'" />
    <AuditView v-else-if="currentPage === 'audit'" />
    <SystemView v-else-if="currentPage === 'system'" />
  </AppShell>

  <DrawerHost v-if="authenticated" />
  <ConfirmModal />
  <ToastHost />
</template>
