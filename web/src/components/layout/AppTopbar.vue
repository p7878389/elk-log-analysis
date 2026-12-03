<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useTheme } from '@/composables/useTheme';
import type { NavPage } from '@/types/ui';
import UserPopover from './UserPopover.vue';

const PAGE_TITLES: Record<NavPage, { title: string; fallbackSub: string }> = {
  overview: { title: '总览', fallbackSub: 'HTTP · 后台快照' },
  workbench: { title: '排障工作台', fallbackSub: 'ELK 检索 · 链路 · 源码定位' },
  storage: { title: '存储与仓库', fallbackSub: '/data + /repos' },
  audit: { title: '审计与日志', fallbackSub: 'mcp.log · admin_audit.log' },
  system: { title: '成员与诊断', fallbackSub: 'tokens.json · ELK · Doctor' },
};

const { user } = useAuth();
const { currentPage, openOpLog, shellMeta } = useNav();
const { activeCount, hasActive } = useTasks();
const { theme, toggleTheme } = useTheme();
const { openTasksDrawer, openQuickGuideDrawer } = useDrawer();

const gitnexusDotTone = computed(() => {
  if (!shellMeta.gitnexusEnabled) return 'muted' as const;
  return shellMeta.gitnexusOnline ? ('success' as const) : ('error' as const);
});

const gitnexusLabel = computed(() => {
  if (!shellMeta.gitnexusEnabled) return 'GitNexus 未启用';
  return shellMeta.gitnexusOnline ? 'GitNexus 在线' : 'GitNexus 离线';
});

const popoverOpen = ref(false);
const menuContainer = ref<HTMLElement | null>(null);

const titleInfo = computed(() => {
  const base = PAGE_TITLES[currentPage.value] ?? PAGE_TITLES.overview;
  const sub =
    currentPage.value === 'overview' && shellMeta.serverSubtitle
      ? shellMeta.serverSubtitle
      : base.fallbackSub;
  return { title: base.title, sub };
});

const avatarLetter = computed(() => {
  const name = user.value?.name || 'A';
  return name.slice(0, 1).toUpperCase();
});

function togglePopover(): void {
  popoverOpen.value = !popoverOpen.value;
}

function closePopover(): void {
  popoverOpen.value = false;
}

function onDocumentClick(e: MouseEvent): void {
  if (!popoverOpen.value) return;
  const target = e.target as Node | null;
  if (menuContainer.value && target && !menuContainer.value.contains(target)) {
    popoverOpen.value = false;
  }
}

function onKeydown(e: KeyboardEvent): void {
  if (e.key === 'Escape' && popoverOpen.value) {
    popoverOpen.value = false;
  }
}

onMounted(() => {
  document.addEventListener('click', onDocumentClick);
  document.addEventListener('keydown', onKeydown);
});

onBeforeUnmount(() => {
  document.removeEventListener('click', onDocumentClick);
  document.removeEventListener('keydown', onKeydown);
});
</script>

<template>
  <header class="topbar">
    <div class="topbar-left">
      <span class="topbar-title">{{ titleInfo.title }}</span>
      <span class="subtle mono topbar-sub truncate">{{ titleInfo.sub }}</span>
    </div>

    <div ref="menuContainer" class="topbar-right">
      <button
        type="button"
        class="btn btn-sm mobile-gitnexus-btn"
        title="点击查看托管 GitNexus 进程日志"
        @click="openOpLog('gitnexus-mcp.log')"
      >
        <StatusDot :tone="gitnexusDotTone" />
        <span>{{ gitnexusLabel }}</span>
      </button>

      <button
        id="tasks-trigger"
        type="button"
        class="btn btn-sm"
        @click="openTasksDrawer"
      >
        <StatusDot :tone="hasActive ? 'info' : 'muted'" :pulse="hasActive" />
        <span>{{ hasActive ? `任务中心 (${activeCount})` : '任务中心' }}</span>
      </button>

      <button
        id="quick-guide-trigger"
        type="button"
        class="btn btn-sm btn-ghost"
        title="查看控制台使用指南"
        aria-label="查看控制台使用指南"
        @click="openQuickGuideDrawer"
      >
        <AppIcon name="help" size="sm" />
        <span>指南</span>
      </button>

      <button
        id="theme-toggle"
        type="button"
        class="btn btn-sm btn-icon btn-ghost"
        :title="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
        :aria-label="theme === 'dark' ? '切换浅色主题' : '切换深色主题'"
        @click="toggleTheme"
      >
        <AppIcon :name="theme === 'dark' ? 'sun' : 'moon'" />
      </button>

      <button
        id="user-menu-btn"
        type="button"
        class="btn btn-sm btn-ghost"
        :aria-expanded="popoverOpen"
        @click.stop="togglePopover"
      >
        <span class="avatar">{{ avatarLetter }}</span>
        <span class="text-fg">{{ user?.name || 'admin' }}</span>
      </button>

      <UserPopover v-if="popoverOpen" @close="closePopover" />
    </div>
  </header>
</template>
