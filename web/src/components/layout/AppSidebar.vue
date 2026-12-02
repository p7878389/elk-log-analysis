<script setup lang="ts">
import { computed, ref } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useAuth } from '@/composables/useAuth';
import { useNav } from '@/composables/useNav';
import type { IconName, NavPage } from '@/types/ui';

interface NavEntry {
  id: NavPage;
  label: string;
  icon: IconName;
}

const NAV_ITEMS: NavEntry[] = [
  { id: 'overview', label: '总览', icon: 'overview' },
  { id: 'workbench', label: '排障工作台', icon: 'workbench' },
  { id: 'storage', label: '存储与仓库', icon: 'storage' },
  { id: 'audit', label: '审计与日志', icon: 'audit' },
  { id: 'system', label: '成员与诊断', icon: 'members' },
];

const SIDEBAR_STORAGE_KEY = 'elk-mcp-sidebar-collapsed';

function loadInitialCollapsed(): boolean {
  if (typeof window === 'undefined') return false;
  try {
    return window.localStorage.getItem(SIDEBAR_STORAGE_KEY) === '1';
  } catch {
    return false;
  }
}

const collapsed = ref<boolean>(loadInitialCollapsed());

function toggleCollapsed(): void {
  collapsed.value = !collapsed.value;
  if (typeof window === 'undefined') return;
  try {
    window.localStorage.setItem(SIDEBAR_STORAGE_KEY, collapsed.value ? '1' : '0');
  } catch {
    // Ignore storage quota / privacy mode errors
  }
}

const { serverVersion } = useAuth();
const { currentPage, navigate, openOpLog, shellMeta } = useNav();

const shortVersion = computed(() => {
  const parts = serverVersion.value.split('.');
  return parts.length >= 2 ? `v${parts[0]}.${parts[1]}` : `v${serverVersion.value}`;
});

const gitnexusLabel = computed(() => {
  if (shellMeta.gitnexusPort) return `GitNexus :${shellMeta.gitnexusPort}`;
  return 'GitNexus';
});

const gitnexusStatusText = computed(() => {
  if (!shellMeta.gitnexusEnabled) return '未启用';
  return shellMeta.gitnexusOnline ? '在线' : '离线';
});

const gitnexusDotTone = computed(() => {
  if (!shellMeta.gitnexusEnabled) return 'muted' as const;
  return shellMeta.gitnexusOnline ? ('success' as const) : ('error' as const);
});
</script>

<template>
  <aside class="sidebar" :class="{ collapsed }">
    <div class="brand">
      <div class="brand-mark">E</div>
      <span class="brand-name">elk-mcp</span>
      <span class="brand-ver mono">{{ shortVersion }}</span>
    </div>

    <nav class="nav-list" aria-label="主导航">
      <button
        v-for="item in NAV_ITEMS"
        :key="item.id"
        type="button"
        class="nav-item"
        :class="{ active: currentPage === item.id }"
        :data-page="item.id"
        :title="collapsed ? item.label : undefined"
        @click="navigate(item.id)"
      >
        <AppIcon :name="item.icon" />
        <span class="nav-label">{{ item.label }}</span>
        <span class="nav-meta">
          <StatusDot
            v-if="item.id === 'overview' && shellMeta.overviewOk !== null"
            :tone="shellMeta.overviewOk ? 'success' : 'warning'"
          />
          <span
            v-else-if="item.id === 'storage' && shellMeta.storageDiskLabel"
            class="mono num"
          >
            {{ shellMeta.storageDiskLabel }}
          </span>
          <StatusDot
            v-else-if="item.id === 'system' && shellMeta.doctorWarnCount > 0"
            tone="warning"
            :title="`Doctor 有 ${shellMeta.doctorWarnCount} 项提醒`"
          />
        </span>
      </button>
    </nav>

    <div class="sidebar-foot">
      <button
        type="button"
        class="sidebar-foot-btn sidebar-collapse-btn"
        :title="collapsed ? '展开侧边栏' : '收起侧边栏'"
        :aria-label="collapsed ? '展开侧边栏' : '收起侧边栏'"
        @click="toggleCollapsed"
      >
        <AppIcon name="sidebar" size="sm" />
        <span class="sidebar-foot-label">{{ collapsed ? '展开侧边栏' : '收起侧边栏' }}</span>
      </button>
      <button
        type="button"
        class="sidebar-foot-btn"
        title="点击查看托管 GitNexus 进程日志"
        @click="openOpLog('gitnexus-mcp.log')"
      >
        <StatusDot :tone="gitnexusDotTone" />
        <span class="sidebar-foot-label truncate">{{ gitnexusLabel }}</span>
        <span class="sidebar-foot-label mono subtle ml-auto">{{ gitnexusStatusText }}</span>
      </button>
    </div>
  </aside>
</template>
