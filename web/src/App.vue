<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, watch } from 'vue';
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

const { authenticated, checking, mustChangePassword, restoreError, init } = useAuth();
const { currentPage } = useNav();
const { fetchTasks, resetTasks, stopPolling } = useTasks();
const { close: closeDrawer } = useDrawer();

// Ensure initial theme attribute is applied on html element
useTheme();

const canEnterConsole = computed(() => authenticated.value && !mustChangePassword.value);

watch(canEnterConsole, (ready) => {
  if (ready) {
    void fetchTasks(true).catch(() => undefined);
  } else {
    closeDrawer();
    resetTasks();
  }
});

onMounted(() => {
  void init();
});

onBeforeUnmount(() => {
  stopPolling();
});
</script>

<template>
  <section v-if="checking || (!authenticated && restoreError)" class="login-screen">
    <div class="login-box">
      <div class="flex gap-2-5">
        <div class="brand-mark brand-mark-lg">E</div>
        <span class="brand-name brand-name-lg">elk-mcp</span>
      </div>
      <p v-if="restoreError && !checking" role="alert">{{ restoreError }}</p>
      <button v-if="restoreError && !checking" type="button" class="btn" @click="init">
        重试
      </button>
      <p v-else class="muted">正在检查管理员会话...</p>
    </div>
  </section>

  <LoginView v-else-if="!canEnterConsole" />

  <AppShell v-else>
    <OverviewView v-if="currentPage === 'overview'" />
    <WorkbenchView v-else-if="currentPage === 'workbench'" />
    <StorageView v-else-if="currentPage === 'storage'" />
    <AuditView v-else-if="currentPage === 'audit'" />
    <SystemView v-else-if="currentPage === 'system'" />
  </AppShell>

  <DrawerHost v-if="canEnterConsole" />
  <ConfirmModal />
  <ToastHost />
</template>
