import { computed, readonly, ref } from 'vue';
import { ApiError, formatApiError, getTask, getTasks } from '@/api/client';
import type { AdminTask, TaskKind } from '@/types/api';
import { useDrawer } from './useDrawer';
import { useToast } from './useToast';

const POLL_INTERVAL_MS = 1200;
const MAX_POLL_DELAY_MS = 30000;

const tasks = ref<AdminTask[]>([]);
const loading = ref(false);
const error = ref<string | null>(null);

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let pollGen = 0;
const completionCallbacks = new Map<string, Array<(task: AdminTask) => void>>();

const TASK_KIND_LABELS: Record<TaskKind, string> = {
  gc: '清理闲置缓存（GC）',
  repo_sync: 'GitLab 仓库同步',
  doctor: '系统诊断',
  index: '重建 GitNexus 索引',
  prepare: '准备工作树与索引',
  clone: '手动 Clone 仓库',
};

export function formatTaskLabel(kind: TaskKind | string): string {
  return TASK_KIND_LABELS[kind as TaskKind] ?? kind;
}

export function formatTaskTarget(target: unknown): string {
  if (target === null || target === undefined) return '—';
  if (typeof target === 'string') return target || '—';
  if (Array.isArray(target)) {
    return target.length ? `${target.length} 项` : '—';
  }
  const obj = target as Record<string, unknown>;
  if (typeof obj.name === 'string' && obj.name) return obj.name;
  if (typeof obj.repo === 'string' && obj.repo) {
    const suffix =
      typeof obj.commit === 'string' && obj.commit
        ? `@${obj.commit.slice(0, 10)}`
        : typeof obj.branch === 'string' && obj.branch
          ? `@${obj.branch}`
          : '';
    return `${obj.repo}${suffix}`;
  }
  if (typeof obj.git_url === 'string' && obj.git_url) return obj.git_url;
  const parts = Object.entries(obj)
    .filter(([, v]) => v !== undefined && v !== null && v !== '')
    .map(([k, v]) => `${k}=${String(v)}`);
  return parts.length ? parts.join(', ') : '—';
}

function isTaskActive(task: AdminTask): boolean {
  return task.status === 'queued' || task.status === 'running';
}

function notifyCompletedIfNeeded(list: AdminTask[]): void {
  if (completionCallbacks.size === 0) return;
  for (const task of list) {
    if (isTaskActive(task)) continue;
    const cbs = completionCallbacks.get(task.id);
    if (cbs && cbs.length > 0) {
      completionCallbacks.delete(task.id);
      for (const cb of cbs) {
        try {
          cb(task);
        } catch {
          // ignore callback errors
        }
      }
    }
  }
}

function upsertTask(task: AdminTask): void {
  const idx = tasks.value.findIndex((t) => t.id === task.id);
  if (idx >= 0) {
    const next = [...tasks.value];
    next[idx] = task;
    tasks.value = next;
  } else {
    tasks.value = [task, ...tasks.value];
  }
  notifyCompletedIfNeeded([task]);
}

function clearPollTimer(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function scheduleNextPoll(gen: number, delay = POLL_INTERVAL_MS): void {
  clearPollTimer();
  const hasRunning = tasks.value.some(isTaskActive);
  if (!hasRunning) return;
  pollTimer = setTimeout(async () => {
    if (gen !== pollGen) return;
    pollTimer = null;
    try {
      const res = await getTasks();
      if (gen !== pollGen) return;
      tasks.value = res.items ?? [];
      error.value = null;
      notifyCompletedIfNeeded(tasks.value);
      scheduleNextPoll(gen);
    } catch (err) {
      if (gen !== pollGen) return;
      error.value = formatApiError(err, '获取任务列表失败');
      if (!(err instanceof ApiError) || err.status >= 500 || [408, 429].includes(err.status)) {
        const retryDelay = Math.min(delay * 2, MAX_POLL_DELAY_MS);
        const retryAfter = err instanceof ApiError ? (err.retryAfter ?? 0) * 1000 : 0;
        scheduleNextPoll(gen, Math.max(retryDelay, retryAfter));
      }
    }
  }, delay);
}

export function useTasks() {
  const { showToast } = useToast();
  const drawer = useDrawer();

  const activeCount = computed(() => tasks.value.filter(isTaskActive).length);
  const hasActive = computed(() => activeCount.value > 0);

  async function fetchTasks(silent = false): Promise<AdminTask[]> {
    if (!silent) loading.value = true;
    error.value = null;
    const gen = ++pollGen;
    clearPollTimer();
    try {
      const res = await getTasks();
      if (gen !== pollGen) return tasks.value;
      tasks.value = res.items ?? [];
      notifyCompletedIfNeeded(tasks.value);
      scheduleNextPoll(gen);
      return tasks.value;
    } catch (err) {
      error.value = formatApiError(err, '获取任务列表失败');
      throw err;
    } finally {
      if (!silent) loading.value = false;
    }
  }

  async function fetchTask(taskId: string): Promise<AdminTask> {
    const task = await getTask(taskId);
    upsertTask(task);
    if (isTaskActive(task) && pollTimer === null) {
      scheduleNextPoll(pollGen);
    }
    return task;
  }

  function getTaskById(taskId: string): AdminTask | undefined {
    return tasks.value.find((t) => t.id === taskId);
  }

  async function dispatchTask(
    submitFn: () => Promise<AdminTask>,
    opts?: {
      label?: string;
      openDrawer?: 'tasks' | 'detail' | false;
      onCompleted?: (task: AdminTask) => void;
    },
  ): Promise<AdminTask> {
    const task = await submitFn();
    upsertTask(task);

    if (opts?.onCompleted) {
      if (!isTaskActive(task)) {
        opts.onCompleted(task);
      } else {
        const list = completionCallbacks.get(task.id) ?? [];
        list.push(opts.onCompleted);
        completionCallbacks.set(task.id, list);
      }
    }

    const label = opts?.label ?? formatTaskLabel(task.kind);
    if (task.audit_warning) {
      showToast(`已派发：${label}（审计提示：${task.audit_warning}）`);
    } else {
      showToast(`已派发后台任务：${label}`);
    }

    if (opts?.openDrawer === 'detail') {
      drawer.openTaskDetailDrawer(task.id);
    } else if (opts?.openDrawer === 'tasks') {
      drawer.openTasksDrawer();
    }

    scheduleNextPoll(++pollGen);
    return task;
  }

  function stopPolling(): void {
    pollGen += 1;
    clearPollTimer();
  }

  function resetTasks(): void {
    stopPolling();
    tasks.value = [];
    error.value = null;
    completionCallbacks.clear();
  }

  return {
    tasks: readonly(tasks),
    loading: readonly(loading),
    error: readonly(error),
    activeCount,
    hasActive,
    fetchTasks,
    fetchTask,
    getTaskById,
    dispatchTask,
    stopPolling,
    resetTasks,
    formatTaskLabel,
    formatTaskTarget,
  };
}
