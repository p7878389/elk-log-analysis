<script setup lang="ts">
import { computed, ref } from 'vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import type { StorageRepoItem, StorageWorktreeItem } from '@/types/api';
import type { StatusTone } from '@/types/ui';

const props = defineProps<{
  repositories: StorageRepoItem[];
  worktrees: StorageWorktreeItem[];
  canMutateCode: boolean;
  codeTooltip?: string;
  loading: boolean;
}>();

const emit = defineEmits<{
  (e: 'refresh'): void;
}>();

const { openPrepareDrawer } = useDrawer();
const { formatBytes, formatDateTime, formatRelativeTime } = useFormat();

const search = ref('');

const worktreesByRepo = computed(() => {
  const map = new Map<string, string[]>();
  for (const wt of props.worktrees) {
    if (wt.kind === 'residue') continue;
    const sep = wt.name.indexOf('@');
    if (sep <= 0) continue;
    const repoName = wt.name.slice(0, sep);
    const refLabel = wt.name.slice(sep + 1);
    const list = map.get(repoName) ?? [];
    list.push(refLabel);
    map.set(repoName, list);
  }
  return map;
});

const filteredRepos = computed(() => {
  const kw = search.value.trim().toLowerCase();
  if (!kw) return props.repositories;
  return props.repositories.filter((r) => {
    const hitName = r.name.toLowerCase().includes(kw);
    const hitPath = Boolean(r.gitlab_path && r.gitlab_path.toLowerCase().includes(kw));
    return hitName || hitPath;
  });
});

function kindTone(kind: StorageRepoItem['kind']): StatusTone {
  if (kind === 'managed') return 'success';
  if (kind === 'stale') return 'error';
  return 'default';
}

function kindLabel(kind: StorageRepoItem['kind']): string {
  if (kind === 'managed') return 'managed';
  if (kind === 'stale') return 'stale';
  return 'local';
}

function repoWorktreesText(repoName: string): string {
  const refs = worktreesByRepo.value.get(repoName);
  if (!refs || refs.length === 0) return '—';
  if (refs.length <= 3) return refs.join(', ');
  return `${refs.slice(0, 3).join(', ')} +${refs.length - 3}`;
}

function handlePrepare(repoName: string): void {
  if (!props.canMutateCode) return;
  openPrepareDrawer({
    repo: repoName,
    onSubmitted: () => {
      emit('refresh');
    },
  });
}
</script>

<template>
  <div class="stack">
    <div class="row">
      <span class="muted text-sm">
        共 <strong class="mono num text-fg">{{ filteredRepos.length }}</strong> 个本地托管仓库
      </span>
      <input
        v-model="search"
        type="text"
        class="w-200"
        placeholder="搜索仓库名或 GitLab 路径..."
        aria-label="搜索托管仓库"
      />
    </div>

    <!-- 7-Column Repos Table -->
    <section class="panel">
      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>仓库目录</th>
              <th>GitLab 路径</th>
              <th>体积</th>
              <th>来源</th>
              <th>已有工作树</th>
              <th>最近 Fetch</th>
              <th class="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && repositories.length === 0">
              <td colspan="7" class="empty-state">正在扫描托管仓库列表...</td>
            </tr>
            <tr v-else-if="filteredRepos.length === 0">
              <td colspan="7" class="empty-state">未找到匹配的托管仓库</td>
            </tr>
            <tr v-for="r in filteredRepos" v-else :key="r.name">
              <td class="mono whitespace-nowrap">
                <strong>{{ r.name }}</strong>
              </td>
              <td class="mono muted">
                {{ r.gitlab_path || '—' }}
              </td>
              <td class="mono num whitespace-nowrap">
                {{ formatBytes(r.size) }}
              </td>
              <td class="whitespace-nowrap">
                <StatusBadge :tone="kindTone(r.kind)" mono>
                  {{ kindLabel(r.kind) }}
                </StatusBadge>
              </td>
              <td class="mono muted max-w-340 truncate" :title="repoWorktreesText(r.name)">
                {{ repoWorktreesText(r.name) }}
              </td>
              <td
                class="mono subtle num whitespace-nowrap"
                :title="r.fetched ? formatDateTime(r.fetched) : undefined"
              >
                {{ r.fetched ? formatRelativeTime(r.fetched) : '—' }}
              </td>
              <td class="text-right whitespace-nowrap">
                <button
                  type="button"
                  class="btn-link"
                  :disabled="!canMutateCode"
                  :title="!canMutateCode ? codeTooltip : undefined"
                  @click="handlePrepare(r.name)"
                >
                  准备索引 →
                </button>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
