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
const { openMemberFormDrawer, openEnvFormDrawer, current, close } = useDrawer();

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
const envsRefreshKey = ref(0);
const envsWritable = ref(false);
const envsReadonlyHint = ref('');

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
      label: 'ELK 环境配置',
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

function handleAddEnv(): void {
  openEnvFormDrawer(null, () => {
    envsRefreshKey.value += 1;
  });
}

function handleEnvsWritable(writable: boolean, hint: string): void {
  envsWritable.value = writable;
  envsReadonlyHint.value = hint;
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
      <button
        v-else-if="activeTab === 'envs'"
        type="button"
        class="btn btn-primary"
        :disabled="!writeEnabled || !envsWritable"
        :title="
          !writeEnabled
            ? (writeHint || '当前来源为只读模式，禁止写操作')
            : !envsWritable
              ? (envsReadonlyHint || '当前 ELK 配置来源不可写')
              : '新增 ELK 环境配置'
        "
        @click="handleAddEnv"
      >
        <AppIcon name="plus" size="sm" />
        <span>新增环境</span>
      </button>
    </div>

    <MembersTab
      v-if="activeTab === 'members'"
      :refresh-key="membersRefreshKey"
      @update:count="memberCount = $event"
    />
    <EnvsTab
      v-else-if="activeTab === 'envs'"
      :refresh-key="envsRefreshKey"
      @update:count="envCount = $event"
      @update:writable="handleEnvsWritable"
    />
    <GitLabSourcesTab v-else-if="activeTab === 'gitlab'" />
    <DoctorTab v-else />
  </div>
</template>
