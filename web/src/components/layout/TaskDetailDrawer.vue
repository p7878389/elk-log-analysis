<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { formatApiError, prepareCode } from '@/api/client';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { PrepareCodeRequest, TaskStatus } from '@/types/api';
import type { DrawerPayloadMap, KeyValueItem, StatusTone } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['task-detail'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const {
  getTaskById,
  fetchTask,
  dispatchTask,
  formatTaskLabel,
  formatTaskTarget,
} = useTasks();
const { openOpLog } = useNav();
const { formatDateTime } = useFormat();
const { showToast } = useToast();

const loading = ref(false);
const fetchError = ref<string | null>(null);
const retrying = ref(false);

const task = computed(() => getTaskById(props.payload.taskId) ?? null);

const drawerTitle = computed(() => `任务 ${props.payload.taskId}`);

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

const kvItems = computed<KeyValueItem[]>(() => {
  if (!task.value) return [];
  return [
    { label: '任务 ID', value: task.value.id, mono: true },
    { label: '操作目标', value: formatTaskTarget(task.value.target), mono: true },
    { label: '发起者', value: task.value.actor, mono: true },
    { label: '创建时间', value: formatDateTime(task.value.created), mono: true, num: true },
  ];
});

const taskLogFile = computed<string | null>(() => {
  if (!task.value) return null;
  if (task.value.log) return task.value.log;
  if (
    task.value.result &&
    typeof task.value.result === 'object' &&
    typeof (task.value.result as Record<string, unknown>).log === 'string'
  ) {
    return (task.value.result as Record<string, unknown>).log as string;
  }
  return null;
});

const outputText = computed<string>(() => {
  if (!task.value) return '';
  if (task.value.error) {
    return task.value.error;
  }
  if (task.value.status === 'queued') {
    return '任务已入队，等待后台执行...';
  }
  if (task.value.status === 'running') {
    return '任务正在后台执行中，状态将自动刷新...';
  }
  if (task.value.result === null || task.value.result === undefined) {
    return '任务已完成，无附加输出。';
  }
  if (typeof task.value.result === 'string') {
    return task.value.result;
  }
  try {
    return JSON.stringify(task.value.result, null, 2);
  } catch {
    return String(task.value.result);
  }
});

async function loadDetail(taskId: string): Promise<void> {
  loading.value = true;
  fetchError.value = null;
  try {
    await fetchTask(taskId);
  } catch (err) {
    fetchError.value = formatApiError(err, '获取任务详情失败');
  } finally {
    loading.value = false;
  }
}

async function onRetry(): Promise<void> {
  if (!task.value?.retry || task.value.retry.mode !== 'prepare') return;
  retrying.value = true;
  try {
    const args = task.value.retry.arguments as unknown as PrepareCodeRequest;
    await dispatchTask(() => prepareCode(args), {
      label: '重试准备工作树与索引',
      openDrawer: 'detail',
    });
  } catch (err) {
    showToast(formatApiError(err, '重试任务失败'), { tone: 'error' });
  } finally {
    retrying.value = false;
  }
}

onMounted(() => {
  void loadDetail(props.payload.taskId);
});

watch(
  () => props.payload.taskId,
  (nextId) => {
    void loadDetail(nextId);
  },
);
</script>

<template>
  <SlideDrawer
    embedded
    :title="drawerTitle"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="fetchError" tone="error">{{ fetchError }}</NoticeBanner>

    <div v-if="loading && !task" class="empty-state">正在加载任务详情...</div>

    <template v-else-if="task">
      <div class="flex gap-2">
        <strong class="text-lg">{{ formatTaskLabel(task.kind) }}</strong>
        <StatusBadge
          :tone="statusTone(task.status)"
          :dot="task.status === 'running' || task.status === 'queued'"
          :pulse="task.status === 'running'"
        >
          {{ statusLabel(task.status) }}
        </StatusBadge>
      </div>

      <NoticeBanner v-if="task.audit_warning" tone="warn">
        审计落盘提示：{{ task.audit_warning }}
      </NoticeBanner>

      <KeyValueGrid :items="kvItems" />

      <div class="stack-sm">
        <h3>执行输出与摘要</h3>
        <CodeViewer :content="outputText" wrap />
      </div>
    </template>

    <template #footer>
      <button
        v-if="taskLogFile"
        type="button"
        class="btn"
        @click="openOpLog(taskLogFile)"
      >
        查看关联日志
      </button>
      <button
        v-if="task && task.status === 'failed' && task.retry?.mode === 'prepare'"
        type="button"
        class="btn btn-primary"
        :disabled="retrying"
        @click="onRetry"
      >
        {{ retrying ? '正在重试...' : '重试准备任务' }}
      </button>
      <button type="button" class="btn" @click="emit('close')">关闭</button>
    </template>
  </SlideDrawer>
</template>
