<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import LineTabs from '@/components/ui/LineTabs.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useNav } from '@/composables/useNav';
import type { LineTabItem, SystemTab } from '@/types/ui';
import DoctorTab from './DoctorTab.vue';
import EnvsTab from './EnvsTab.vue';
import GitLabSourcesTab from './GitLabSourcesTab.vue';
import MembersTab from './MembersTab.vue';
import TokenRevealDrawer from './TokenRevealDrawer.vue';

const { systemTab, setSystemTab, tokenReveal, closeTokenReveal, shellMeta } = useNav();
const { writeEnabled, writeHint } = useAuth();
const { openMemberFormDrawer, current, close } = useDrawer();

function clearMemberCredentials(): void {
  closeTokenReveal();
  if (current.value?.type === 'member-token') close();
}

onMounted(() => window.addEventListener('pagehide', clearMemberCredentials));
onBeforeUnmount(() => {
  window.removeEventListener('pagehide', clearMemberCredentials);
  clearMemberCredentials();
});

const memberCount = ref<number | null>(null);
const envCount = ref<number | null>(null);
const membersRefreshKey = ref(0);

const activeTab = computed<SystemTab>({
  get: () => systemTab.value,
  set: (v) => setSystemTab(v),
});

const tabs = computed<LineTabItem<SystemTab>[]>(() => {
  const warnCount = shellMeta.doctorWarnCount;
  return [
    {
      value: 'members',
      label: '成员权限',
      badge: memberCount.value !== null ? memberCount.value : undefined,
    },
    {
      value: 'envs',
      label: 'ELK 环境状态',
      badge: envCount.value !== null ? envCount.value : undefined,
    },
    { value: 'gitlab', label: 'GitLab 来源' },
    {
      value: 'doctor',
      label: '系统诊断 Doctor',
      badge: warnCount > 0 ? `${warnCount}W` : undefined,
      badgeTone: warnCount > 0 ? 'warning' : 'success',
    },
  ];
});

function handleAddMember(): void {
  openMemberFormDrawer(null, () => {
    membersRefreshKey.value += 1;
  });
}
</script>

<template>
  <TokenRevealDrawer
    v-if="tokenReveal"
    full-page
    :payload="tokenReveal"
    @close="closeTokenReveal"
  />

  <div v-else class="stack">
    <div class="row">
      <LineTabs v-model="activeTab" :tabs="tabs" bare />
      <button
        v-if="activeTab === 'members'"
        type="button"
        class="btn btn-primary"
        :disabled="!writeEnabled"
        :title="!writeEnabled ? (writeHint || '当前来源为只读模式，禁止写操作') : '新增成员 Token'"
        @click="handleAddMember"
      >
        <AppIcon name="plus" size="sm" />
        <span>新增成员</span>
      </button>
    </div>

    <MembersTab
      v-if="activeTab === 'members'"
      :refresh-key="membersRefreshKey"
      @update:count="memberCount = $event"
    />
    <EnvsTab
      v-else-if="activeTab === 'envs'"
      @update:count="envCount = $event"
    />
    <GitLabSourcesTab v-else-if="activeTab === 'gitlab'" />
    <DoctorTab v-else />
  </div>
</template>
