<script setup lang="ts">
import { computed } from 'vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';

const emit = defineEmits<{
  (e: 'close'): void;
}>();

const { user, tokensStorage, logout } = useAuth();
const { navigate } = useNav();
const { openTasksDrawer, openChangePasswordDrawer, close: closeDrawer } = useDrawer();
const { resetTasks } = useTasks();

const storageSummary = computed(() => {
  if (tokensStorage.value.writable) {
    return `${tokensStorage.value.path || 'tokens.json'} · 热生效可写`;
  }
  return tokensStorage.value.reason || '只读模式（环境变量托管）';
});

function goMembers(): void {
  emit('close');
  navigate('system', { systemTab: 'members' });
}

function goTasks(): void {
  emit('close');
  openTasksDrawer();
}

function goChangePassword(): void {
  emit('close');
  openChangePasswordDrawer();
}

async function onLogout(): Promise<void> {
  emit('close');
  closeDrawer();
  resetTasks();
  await logout();
}
</script>

<template>
  <div id="user-popover" class="popover" role="menu">
    <div class="popover-head">
      <div class="font-semibold text-md">{{ user?.name || 'admin' }}</div>
      <div class="flex gap-1 mt-1-5">
        <StatusBadge v-if="user?.admin" tone="info">admin</StatusBadge>
        <StatusBadge v-if="user?.prod" tone="error">prod</StatusBadge>
        <StatusBadge v-if="user?.code" tone="success">code</StatusBadge>
      </div>
      <div class="subtle mono text-2xs mt-1-5 truncate" :title="storageSummary">
        {{ storageSummary }}
      </div>
    </div>

    <button type="button" class="popover-item" role="menuitem" @click="goMembers">
      管理成员与权限
    </button>
    <button type="button" class="popover-item" role="menuitem" @click="goTasks">
      查看后台任务
    </button>
    <button
      id="change-password-btn"
      type="button"
      class="popover-item"
      role="menuitem"
      @click="goChangePassword"
    >
      修改密码
    </button>
    <button
      id="logout-btn"
      type="button"
      class="popover-item danger"
      role="menuitem"
      @click="onLogout"
    >
      退出登录
    </button>
  </div>
</template>
