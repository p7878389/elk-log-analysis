<script setup lang="ts">
import { computed, ref } from 'vue';
import LineTabs from '@/components/ui/LineTabs.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import { useNav } from '@/composables/useNav';
import type { AuditTab, LineTabItem, SegmentedOption } from '@/types/ui';
import CallsAuditTab from './CallsAuditTab.vue';
import ChangesAuditTab from './ChangesAuditTab.vue';
import OpLogsTab from './OpLogsTab.vue';

export type CallsWindowOption = '24h' | '7d' | '30d';

const { auditTab, setAuditTab } = useNav();

const callsWindow = ref<CallsWindowOption>('7d');

const tabs: LineTabItem<AuditTab>[] = [
  { value: 'calls', label: 'MCP 调用审计' },
  { value: 'changes', label: '管理变更审计' },
  { value: 'oplogs', label: '运维日志查看器' },
];

const windowOptions: SegmentedOption<CallsWindowOption>[] = [
  { value: '24h', label: '近 24h' },
  { value: '7d', label: '近 7 天' },
  { value: '30d', label: '近 30 天' },
];

const activeTab = computed<AuditTab>({
  get: () => auditTab.value,
  set: (v) => setAuditTab(v),
});
</script>

<template>
  <div class="stack">
    <div class="row">
      <LineTabs v-model="activeTab" :tabs="tabs" bare />
      <SegmentedControl
        v-if="activeTab === 'calls'"
        v-model="callsWindow"
        :options="windowOptions"
      />
    </div>

    <CallsAuditTab v-if="activeTab === 'calls'" :window="callsWindow" />
    <ChangesAuditTab v-else-if="activeTab === 'changes'" />
    <OpLogsTab v-else />
  </div>
</template>
