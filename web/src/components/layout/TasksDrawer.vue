<script setup lang="ts">
import { onMounted } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useTasks } from '@/composables/useTasks';
import type { TaskStatus } from '@/types/api';
import type { StatusTone } from '@/types/ui';

defineProps<{
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const {
  tasks,
  loading,
  error,
  fetchTasks,
  formatTaskLabel,
  formatTaskTarget,
} = useTasks();
const { openTaskDetailDrawer } = useDrawer();
const { formatRelativeTime, formatShortTime } = useFormat();

function statusTone(status: TaskStatus): StatusTone {
  if (status === 'running' || status === 'queued') return 'info';
  if (status === 'success') return 'success';
  return 'error';
}

function statusLabel(status: TaskStatus): string {
  if (status === 'queued') return '排队中';
  if (status === 'running') return '运行中';
  if (status === 'success') return '成功';
  return '失败';
}

onMounted(() => {
  void fetchTasks(tasks.value.length > 0).catch(() => undefined);
});
</script>

<template>
  <SlideDrawer
    embedded
    title="后台任务中心"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <div class="flex-nowrap justify-between gap-3">
      <p class="muted text-sm flex-1 min-w-0">
        同步、索引构建、GC 与诊断均在后台异步执行，切换页面不会打断任务进度。
      </p>
      <button
        type="button"
        class="btn btn-sm shrink-0"
        :disabled="loading"
        @click="fetchTasks(false)"
      >
        <AppIcon name="refresh" size="sm" />
        <span>刷新</span>
      </button>
    </div>

    <NoticeBanner v-if="error" tone="error">{{ error }}</NoticeBanner>

    <div v-if="loading && tasks.length === 0" class="panel">
      <div class="empty-state">正在加载后台任务...</div>
    </div>

    <div v-else-if="tasks.length === 0" class="panel">
      <div class="empty-state">暂无后台任务记录</div>
    </div>

    <div v-else class="panel">
      <div
        v-for="task in tasks"
        :key="task.id"
        class="panel-list-item clickable"
        @click="openTaskDetailDrawer(task.id)"
      >
        <div class="stack-xs flex-1 min-w-0">
          <div class="flex gap-1-5">
            <strong>{{ formatTaskLabel(task.kind) }}</strong>
            <StatusBadge
              :tone="statusTone(task.status)"
              :dot="task.status === 'running' || task.status === 'queued'"
              :pulse="task.status === 'running'"
            >
              {{ statusLabel(task.status) }}
            </StatusBadge>
          </div>
          <div class="mono muted truncate text-xs">
            {{ formatTaskTarget(task.target) }} · {{ task.actor }}
          </div>
        </div>
        <div class="stack-xs text-right shrink-0">
          <span class="mono subtle num text-xs">{{ formatShortTime(task.created) }}</span>
          <span class="mono muted num text-2xs">{{ formatRelativeTime(task.created) }}</span>
        </div>
      </div>
    </div>
  </SlideDrawer>
</template>
