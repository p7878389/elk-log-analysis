<script setup lang="ts">
import { computed, ref } from 'vue';
import { ApiError, deleteWorktree, formatApiError, rebuildIndex } from '@/api/client';
import FilterChip from '@/components/ui/FilterChip.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useConfirm } from '@/composables/useConfirm';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { RebuildIndexRequest, StorageWorktreeItem, WorktreeState } from '@/types/api';
import type { StatusTone } from '@/types/ui';

type WorktreeFilter = 'all' | 'expired' | 'failed' | 'residue' | 'dirty';

const props = defineProps<{
  worktrees: StorageWorktreeItem[];
  writeEnabled: boolean;
  canMutateCode: boolean;
  writeTooltip?: string;
  codeTooltip?: string;
  loading: boolean;
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
  (e: 'deleted', name: string): void;
}>();

const { openOpLog } = useNav();
const { confirm } = useConfirm();
const { dispatchTask } = useTasks();
const { showToast } = useToast();
const { formatBytes } = useFormat();

const activeFilter = ref<WorktreeFilter>('all');
const search = ref('');
const deletingName = ref<string | null>(null);
const rebuildingName = ref<string | null>(null);

function isDeletable(w: StorageWorktreeItem): boolean {
  return !w.protected && !w.leased && !w.dirty && w.state !== 'building';
}

function isCleanableCandidate(w: StorageWorktreeItem): boolean {
  return w.expired && isDeletable(w);
}

const cleanableCount = computed(() =>
  props.worktrees.filter(isCleanableCandidate).length,
);

const failedCount = computed(() =>
  props.worktrees.filter((w) => w.state === 'failed').length,
);

const residueCount = computed(() =>
  props.worktrees.filter((w) => w.kind === 'residue').length,
);

const dirtyCount = computed(() =>
  props.worktrees.filter((w) => w.dirty === true).length,
);

const filteredWorktrees = computed(() => {
  const kw = search.value.trim().toLowerCase();
  return props.worktrees.filter((w) => {
    if (kw) {
      const hitName = w.name.toLowerCase().includes(kw);
      const hitCommit = Boolean(w.commit && w.commit.toLowerCase().includes(kw));
      if (!hitName && !hitCommit) return false;
    }
    if (activeFilter.value === 'expired') return isCleanableCandidate(w);
    if (activeFilter.value === 'failed') return w.state === 'failed';
    if (activeFilter.value === 'residue') return w.kind === 'residue';
    if (activeFilter.value === 'dirty') return w.dirty === true;
    return true;
  });
});

function stateTone(state: WorktreeState): StatusTone {
  if (state === 'fresh') return 'success';
  if (state === 'building') return 'info';
  if (state === 'failed') return 'error';
  if (state === 'stale' || state === 'unknown') return 'warning';
  return 'default';
}

function deleteDisabledReason(w: StorageWorktreeItem): string | undefined {
  if (!props.writeEnabled) return props.writeTooltip || '当前处于只读模式';
  if (w.state === 'building') return '索引正在构建中，暂不可删除';
  if (w.leased) return '当前处于租约保护中，暂不可删除';
  if (w.dirty) return '工作树存在未清理改动（脏目录），暂不可直接删除';
  if (w.protected) return '当前受服务端保护，暂不可删除';
  return undefined;
}

function rebuildDisabledReason(w: StorageWorktreeItem): string | undefined {
  if (!props.canMutateCode) return props.codeTooltip || '缺少写入或查源码权限';
  if (w.state === 'building') return '索引正在构建中';
  return undefined;
}

async function handleRebuild(w: StorageWorktreeItem): Promise<void> {
  if (!props.canMutateCode || w.state === 'building' || rebuildingName.value) return;
  const accepted = await confirm({
    title: '重建 GitNexus 索引',
    desc: `将为 ${w.name} 派发后台强制索引重建任务，可在右上角「任务中心」查看进度与日志。`,
    confirmText: '开始重建',
    note: w.commit ? `当前 Commit：${w.commit.slice(0, 10)}` : undefined,
  });
  if (!accepted) return;

  rebuildingName.value = w.name;
  try {
    const req: RebuildIndexRequest = { name: w.name };
    if (w.version) req.version = w.version;
    if (w.commit) req.commit = w.commit;
    await dispatchTask(() => rebuildIndex(req), {
      label: `重建索引 · ${w.name}`,
      openDrawer: 'tasks',
      onCompleted: () => {
        emit('refresh');
      },
    });
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      showToast(`${formatApiError(err, '工作树状态已变化')}，正在刷新列表`, { tone: 'error' });
      emit('refresh');
    } else {
      showToast(formatApiError(err, '派发索引重建失败'), { tone: 'error' });
    }
  } finally {
    rebuildingName.value = null;
  }
}

async function handleDelete(w: StorageWorktreeItem): Promise<void> {
  if (!props.writeEnabled || !isDeletable(w) || deletingName.value) return;
  const accepted = await confirm({
    title: '删除缓存工作树',
    desc: `确定安全删除 ${w.name}（约 ${formatBytes(w.size)}）？服务端将校验目录版本，先注销 GitNexus 索引再移除目录并记入管理变更审计。`,
    confirmText: '确认删除',
    danger: true,
    note: w.kind === 'residue' ? '该目录为 .stale 残留目录，将直接安全移除。' : undefined,
  });
  if (!accepted) return;

  deletingName.value = w.name;
  try {
    const res = await deleteWorktree({
      name: w.name,
      version: w.version,
    });
    if (res.audit_warning) {
      showToast(`已安全删除 ${res.name}（审计提示：${res.audit_warning}）`);
    } else {
      showToast(`已安全删除 ${res.name}`);
    }
    emit('deleted', w.name);
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      showToast(`删除被拒绝（409）：${formatApiError(err, '目录已变更或受保护')}，已刷新最新状态`, {
        tone: 'error',
      });
      emit('refresh');
    } else if (err instanceof ApiError && err.status === 404) {
      showToast(`目录 ${w.name} 已不存在，正在刷新列表`);
      emit('deleted', w.name);
    } else {
      showToast(formatApiError(err, `删除 ${w.name} 失败`), { tone: 'error' });
    }
  } finally {
    deletingName.value = null;
  }
}
</script>

<template>
  <div class="stack">
    <!-- Filter Chips & Search -->
    <div class="row">
      <div class="flex">
        <FilterChip :active="activeFilter === 'all'" @click="activeFilter = 'all'">
          全部 ({{ worktrees.length }})
        </FilterChip>
        <FilterChip :active="activeFilter === 'expired'" @click="activeFilter = 'expired'">
          可清理 ({{ cleanableCount }})
        </FilterChip>
        <FilterChip :active="activeFilter === 'failed'" @click="activeFilter = 'failed'">
          索引失败{{ failedCount ? ` (${failedCount})` : '' }}
        </FilterChip>
        <FilterChip :active="activeFilter === 'residue'" @click="activeFilter = 'residue'">
          残留目录{{ residueCount ? ` (${residueCount})` : '' }}
        </FilterChip>
        <FilterChip :active="activeFilter === 'dirty'" @click="activeFilter = 'dirty'">
          有改动{{ dirtyCount ? ` (${dirtyCount})` : '' }}
        </FilterChip>
      </div>
      <input
        v-model="search"
        type="text"
        class="w-200"
        placeholder="搜索工作树或 Commit..."
        aria-label="搜索缓存工作树"
      />
    </div>

    <!-- 7-Column Worktrees Table -->
    <section class="panel">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>Worktree 名称</th>
              <th>类型</th>
              <th>Commit</th>
              <th>索引状态</th>
              <th>总占用 (源码+索引)</th>
              <th>闲置 / 阈值</th>
              <th class="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && worktrees.length === 0">
              <td colspan="7" class="empty-state">正在扫描缓存 Worktree 列表...</td>
            </tr>
            <tr v-else-if="filteredWorktrees.length === 0">
              <td colspan="7" class="empty-state">当前筛选条件下无缓存工作树</td>
            </tr>
            <tr
              v-for="w in filteredWorktrees"
              v-else
              :key="w.name"
              :class="{ 'row-highlight': w.state === 'failed' || w.kind === 'residue' }"
            >
              <td class="mono">
                <div class="flex gap-1-5">
                  <strong>{{ w.name }}</strong>
                  <StatusBadge v-if="w.leased" tone="info">租约保护</StatusBadge>
                  <StatusBadge v-if="w.dirty === true" tone="warning">脏目录</StatusBadge>
                  <StatusBadge v-else-if="w.dirty === null && w.kind !== 'residue'" tone="warning">
                    状态未知
                  </StatusBadge>
                  <StatusBadge
                    v-if="w.protected && !w.leased && w.state !== 'building'"
                    tone="default"
                  >
                    受保护
                  </StatusBadge>
                </div>
              </td>
              <td class="whitespace-nowrap">
                <span v-if="w.kind === 'branch'">分支</span>
                <span v-else-if="w.kind === 'exact'">精确提交</span>
                <span v-else class="text-error">.stale 残留</span>
              </td>
              <td class="mono muted whitespace-nowrap">
                {{ w.commit ? w.commit.slice(0, 10) : '—' }}
              </td>
              <td>
                <StatusBadge
                  :tone="stateTone(w.state)"
                  :dot="w.state === 'fresh' || w.state === 'building' || w.state === 'failed' || w.state === 'stale'"
                  :pulse="w.state === 'building'"
                  mono
                >
                  {{ w.state }}
                </StatusBadge>
              </td>
              <td class="mono num whitespace-nowrap">
                <strong>{{ formatBytes(w.size) }}</strong>
                <span class="subtle text-xs">
                  ({{ formatBytes(w.source_bytes) }} + {{ formatBytes(w.index_bytes) }})
                </span>
              </td>
              <td
                class="mono num whitespace-nowrap"
                :class="w.expired || (w.limit_days > 0 && w.idle_days >= w.limit_days) ? 'text-warning' : 'muted'"
              >
                {{ w.idle_days.toFixed(1) }}d / {{ w.limit_days > 0 ? `${w.limit_days}d` : '∞' }}
              </td>
              <td class="text-right whitespace-nowrap">
                <div class="flex justify-end gap-2-5">
                  <button
                    v-if="w.kind !== 'residue'"
                    type="button"
                    class="btn-link"
                    @click="openOpLog(`index/${w.name}.log`)"
                  >
                    日志
                  </button>
                  <button
                    v-if="w.kind !== 'residue'"
                    type="button"
                    class="btn-link"
                    :disabled="!canMutateCode || w.state === 'building' || rebuildingName === w.name"
                    :title="rebuildDisabledReason(w)"
                    @click="handleRebuild(w)"
                  >
                    {{ rebuildingName === w.name ? '派发中...' : '重建' }}
                  </button>
                  <button
                    type="button"
                    class="btn-link btn-link-danger"
                    :disabled="!writeEnabled || !isDeletable(w) || deletingName === w.name"
                    :title="deleteDisabledReason(w)"
                    @click="handleDelete(w)"
                  >
                    {{ deletingName === w.name ? '删除中...' : '删除' }}
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
