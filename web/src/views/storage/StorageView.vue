<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { formatApiError, getStorage, syncRepos } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import LineTabs from '@/components/ui/LineTabs.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StackedBar from '@/components/ui/StackedBar.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { StorageSnapshot } from '@/types/api';
import type { LineTabItem, StackedBarSegment, StorageTab } from '@/types/ui';
import ReposTab from './ReposTab.vue';
import WorktreesTab from './WorktreesTab.vue';

const POLL_INTERVAL_MS = 400;

const { user, writeEnabled, writeHint } = useAuth();
const { storageTab, setStorageTab, updateShellMeta } = useNav();
const { openGcDrawer, openCloneDrawer } = useDrawer();
const { dispatchTask } = useTasks();
const { showToast } = useToast();
const { formatBytes, formatBytesCompactG, formatBytesGB, formatDurationSec, formatShortTime } =
  useFormat();

const snap = ref<StorageSnapshot | null>(null);
const loading = ref(true);
const refreshingManual = ref(false);
const error = ref<string | null>(null);
const syncingRepos = ref(false);
const runtimeExpanded = ref(false);

let pollTimer: ReturnType<typeof setTimeout> | null = null;
let requestGen = 0;
let unmounted = false;

const canMutateCode = computed(() => writeEnabled.value && Boolean(user.value?.code));

const writeTooltip = computed(() =>
  !writeEnabled.value ? writeHint.value || '当前处于只读模式（未配置允许写操作的 Origin）' : '',
);

const codeTooltip = computed(() => {
  if (!writeEnabled.value) return writeTooltip.value;
  if (!user.value?.code) return '当前账号缺少查源码（code）权限';
  return '';
});

const data = computed(() => snap.value?.data ?? null);
const worktrees = computed(() => data.value?.worktrees ?? []);
const repositories = computed(() => data.value?.repositories ?? []);

const cleanableBytes = computed(() =>
  worktrees.value
    .filter((w) => w.expired && !w.protected && !w.leased && !w.dirty && w.state !== 'building')
    .reduce((sum, w) => sum + w.size, 0),
);

const cleanableCount = computed(
  () =>
    worktrees.value.filter(
      (w) => w.expired && !w.protected && !w.leased && !w.dirty && w.state !== 'building',
    ).length,
);

const volumeSegments = computed<StackedBarSegment[]>(() => {
  const d = data.value;
  if (!d) return [];
  const v = d.volumes ?? {};
  const indexBytes = v['工作树索引'] ?? d.worktrees_index_bytes ?? 0;
  const codeBytes = v['工作树源码'] ?? d.worktrees_code_bytes ?? 0;
  const repoBytes = v['主仓库'] ?? d.repos_bytes ?? 0;
  const logBytes = v['索引任务及日志'] ?? 0;
  const toolsBytes = (v['GitNexus 工具卷'] ?? 0) + (v['GitNexus 注册表'] ?? 0);

  return [
    { key: 'index', label: 'GitNexus 索引', value: indexBytes, tone: 'chart-1' },
    { key: 'source', label: 'Worktree 源码', value: codeBytes, tone: 'chart-2' },
    { key: 'repos', label: '/repos 主仓库', value: repoBytes, tone: 'chart-5' },
    { key: 'logs', label: '日志与运行时', value: logBytes, tone: 'chart-4' },
    { key: 'tools', label: '工具卷与注册表', value: toolsBytes, tone: 'chart-3' },
  ];
});

const extraPartitions = computed(() => {
  const parts = data.value?.partitions;
  if (!parts) return [];
  const entries = Object.entries(parts);
  if (entries.length <= 1) return [];
  return entries.map(([path, info]) => ({
    path,
    used: info.used,
    total: info.total,
    free: info.free,
  }));
});

const runtimeSections = computed(() => {
  const rt = data.value?.runtime ?? {};
  return Object.entries(rt)
    .filter(([, list]) => Array.isArray(list) && list.length > 0)
    .map(([label, items]) => ({ label, items }));
});

const scanErrors = computed(() => data.value?.errors ?? []);

const totalWarningItems = computed(
  () =>
    runtimeSections.value.reduce((sum, s) => sum + s.items.length, 0) +
    scanErrors.value.length,
);

const tabs = computed<LineTabItem<StorageTab>[]>(() => [
  {
    value: 'worktrees',
    label: '缓存 Worktree 与索引',
    badge: worktrees.value.length,
  },
  {
    value: 'repos',
    label: '托管仓库 /repos',
    badge: repositories.value.length,
  },
]);

function clearPollTimer(): void {
  if (pollTimer !== null) {
    clearTimeout(pollTimer);
    pollTimer = null;
  }
}

function schedulePollIfNeeded(gen: number, nextSnap: StorageSnapshot): void {
  clearPollTimer();
  if (unmounted) return;
  if (!nextSnap.refreshing && nextSnap.status !== 'unprobed') return;
  pollTimer = setTimeout(() => {
    if (unmounted || gen !== requestGen) return;
    void loadStorage(false, true);
  }, POLL_INTERVAL_MS);
}

async function loadStorage(force = false, silent = false): Promise<void> {
  const gen = ++requestGen;
  clearPollTimer();
  if (!silent) {
    if (snap.value) {
      refreshingManual.value = true;
    } else {
      loading.value = true;
    }
  }
  error.value = null;

  try {
    const res = await getStorage(force);
    if (unmounted || gen !== requestGen) return;
    snap.value = res;
    if (res.data) {
      const cacheBytes = res.data.worktrees_bytes + res.data.repos_bytes;
      updateShellMeta({
        storageDiskLabel: formatBytesCompactG(
          cacheBytes > 0 ? cacheBytes : res.data.disk_used_bytes,
        ),
      });
    }
    schedulePollIfNeeded(gen, res);
  } catch (err) {
    if (unmounted || gen !== requestGen) return;
    const msg = formatApiError(err, '获取存储与仓库状态失败');
    error.value = msg;
    if (force) {
      showToast(msg, { tone: 'error' });
    }
  } finally {
    if (!unmounted && gen === requestGen) {
      loading.value = false;
      refreshingManual.value = false;
    }
  }
}

async function handleSyncRepos(): Promise<void> {
  if (!canMutateCode.value || syncingRepos.value) return;
  syncingRepos.value = true;
  try {
    await dispatchTask(() => syncRepos(), {
      label: 'GitLab 仓库同步',
      openDrawer: 'tasks',
      onCompleted: () => {
        void loadStorage(true, true);
      },
    });
  } catch (err) {
    showToast(formatApiError(err, '触发仓库同步失败'), { tone: 'error' });
  } finally {
    syncingRepos.value = false;
  }
}

function handleWorktreeDeleted(name: string): void {
  const cur = snap.value;
  if (cur?.data?.worktrees) {
    const kept = cur.data.worktrees.filter((w) => w.name !== name);
    if (kept.length !== cur.data.worktrees.length) {
      const counts = {
        fresh: 0,
        stale: 0,
        building: 0,
        failed: 0,
        missing: 0,
        residue: 0,
        total: kept.length,
      };
      for (const w of kept) {
        if (w.state !== 'unknown') {
          counts[w.state] += 1;
        }
      }
      snap.value = {
        ...cur,
        data: {
          ...cur.data,
          worktrees: kept,
          worktrees_bytes: kept.reduce((s, w) => s + w.size, 0),
          worktrees_code_bytes: kept.reduce((s, w) => s + w.source_bytes, 0),
          worktrees_index_bytes: kept.reduce((s, w) => s + w.index_bytes, 0),
          worktree_counts: counts,
        },
      };
    }
  }
  void loadStorage(true, true);
}

function handleOpenGc(): void {
  if (!writeEnabled.value) return;
  openGcDrawer({
    branchDays: data.value?.gc_policy.branch_days,
    exactDays: data.value?.gc_policy.exact_days,
    onCompleted: () => {
      void loadStorage(true, true);
    },
  });
}

function handleOpenClone(): void {
  if (!canMutateCode.value) return;
  openCloneDrawer(() => {
    void loadStorage(true, true);
  });
}

onMounted(() => {
  void loadStorage(false, false);
});

onBeforeUnmount(() => {
  unmounted = true;
  requestGen += 1;
  clearPollTimer();
});
</script>

<template>
  <div class="stack-lg">
    <!-- Page Header -->
    <div class="row">
      <div class="stack-xs">
        <div class="flex">
          <h1>存储与仓库</h1>
          <StatusBadge v-if="snap?.refreshing" tone="info" dot pulse>
            后台扫描中
          </StatusBadge>
        </div>
        <p class="muted text-sm">
          统一管理缓存 Worktree、GitNexus 索引、闲置空间清理与 GitLab 托管仓库
          <template v-if="snap?.collected_at">
            · 快照更新于 <span class="mono num">{{ formatShortTime(snap.collected_at) }}</span>
          </template>
        </p>
      </div>

      <div class="flex">
        <button
          type="button"
          class="btn"
          :disabled="refreshingManual || Boolean(snap?.refreshing)"
          @click="loadStorage(true, false)"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ refreshingManual || snap?.refreshing ? '扫描中...' : '刷新' }}</span>
        </button>
        <button
          type="button"
          class="btn"
          :disabled="!canMutateCode"
          :title="codeTooltip || undefined"
          @click="handleOpenClone"
        >
          <AppIcon name="plus" size="sm" />
          <span>手动 Clone</span>
        </button>
        <button
          type="button"
          class="btn"
          :disabled="!canMutateCode || syncingRepos"
          :title="codeTooltip || undefined"
          @click="handleSyncRepos"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ syncingRepos ? '同步中...' : '同步仓库' }}</span>
        </button>
        <button
          type="button"
          class="btn btn-primary"
          :disabled="!writeEnabled"
          :title="writeTooltip || undefined"
          @click="handleOpenGc"
        >
          <AppIcon name="trash" size="sm" />
          <span>
            清理闲置缓存{{ cleanableCount > 0 ? ` (${formatBytes(cleanableBytes)})` : '' }}
          </span>
        </button>
      </div>
    </div>

    <NoticeBanner v-if="error || snap?.error" tone="error">
      <span>{{ error || snap?.error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="loadStorage(true, false)">重试</button>
      </template>
    </NoticeBanner>

    <!-- Volume Space Distribution Panel -->
    <section class="panel panel-pad stack">
      <div class="row">
        <div class="flex">
          <h2>卷空间分布</h2>
          <template v-if="data">
            <span class="mono num font-semibold text-md">
              {{ formatBytesGB(data.disk_used_bytes, 1) }}
            </span>
            <span class="muted num text-sm">
              / {{ formatBytesGB(data.disk_total_bytes, 1) }} 分区已用 ({{ data.disk_used_pct.toFixed(1) }}%) ·
              剩余 {{ formatBytesGB(data.disk_free_bytes, 1) }}
            </span>
          </template>
          <span v-else class="muted text-sm">正在采集磁盘与卷空间统计...</span>
        </div>

        <span v-if="data" class="mono subtle text-xs">
          分支 GC {{ data.gc_policy.branch_days }}d · Exact {{ data.gc_policy.exact_days }}d · 租约
          {{ formatDurationSec(data.gc_policy.lease_sec) }}
        </span>
      </div>

      <StackedBar
        :segments="volumeSegments"
        size="lg"
        aria-label="卷空间分布"
      />

      <div v-if="data" class="flex gap-4 text-sm">
        <span
          v-for="seg in volumeSegments"
          :key="seg.key"
          class="flex gap-1-5"
        >
          <span class="legend-dot" :class="`bg-${seg.tone}`" />
          <span class="text-secondary">{{ seg.label }}</span>
          <strong class="mono num">{{ formatBytes(seg.value) }}</strong>
        </span>
      </div>

      <div v-if="extraPartitions.length > 0" class="flex gap-3 pt-2 border-t text-xs muted mono num">
        <span v-for="p in extraPartitions" :key="p.path">
          {{ p.path }}：{{ formatBytes(p.used) }} / {{ formatBytes(p.total) }}（余 {{ formatBytes(p.free) }}）
        </span>
      </div>

      <!-- Optional Collapsible Runtime Warnings / Scan Errors -->
      <div v-if="totalWarningItems > 0" class="stack-sm">
        <NoticeBanner tone="warn">
          <span>
            检测到 {{ totalWarningItems }} 条运行时异常或孤儿登记（孤儿文件、失效登记或扫描警告）
          </span>
          <template #actions>
            <button
              type="button"
              class="btn btn-sm"
              @click="runtimeExpanded = !runtimeExpanded"
            >
              {{ runtimeExpanded ? '收起详情' : '展开详情' }}
            </button>
          </template>
        </NoticeBanner>

        <div v-if="runtimeExpanded" class="runtime-details stack-sm">
          <div v-for="sec in runtimeSections" :key="sec.label" class="stack-xs">
            <h3 class="text-sm">{{ sec.label }}（{{ sec.items.length }}）</h3>
            <ul class="runtime-list mono text-xs muted">
              <li v-for="entry in sec.items" :key="entry">{{ entry }}</li>
            </ul>
          </div>
          <div v-if="scanErrors.length > 0" class="stack-xs">
            <h3 class="text-sm text-error">扫描错误（{{ scanErrors.length }}）</h3>
            <ul class="runtime-list mono text-xs text-error">
              <li v-for="(msg, idx) in scanErrors" :key="idx">{{ msg }}</li>
            </ul>
          </div>
        </div>
      </div>
    </section>

    <!-- Tabs: Worktrees / Repos -->
    <div class="stack">
      <LineTabs
        :model-value="storageTab"
        :tabs="tabs"
        @update:model-value="setStorageTab"
      />

      <WorktreesTab
        v-if="storageTab === 'worktrees'"
        :worktrees="worktrees"
        :write-enabled="writeEnabled"
        :can-mutate-code="canMutateCode"
        :write-tooltip="writeTooltip"
        :code-tooltip="codeTooltip"
        :loading="loading"
        @refresh="loadStorage(true, true)"
        @deleted="handleWorktreeDeleted"
      />

      <ReposTab
        v-else
        :repositories="repositories"
        :worktrees="worktrees"
        :can-mutate-code="canMutateCode"
        :code-tooltip="codeTooltip"
        :loading="loading"
        @refresh="loadStorage(true, true)"
      />
    </div>
  </div>
</template>

<style scoped>
.runtime-details {
  padding: 10px 14px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--surface-subtle);
}

.runtime-list {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 2px;
  word-break: break-all;
}
</style>
