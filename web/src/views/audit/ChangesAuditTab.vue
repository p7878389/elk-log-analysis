<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { formatApiError, getAuditLogs } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import type { AdminAuditItem, AuditLogResponse } from '@/types/api';

const { openTaskDetailDrawer } = useDrawer();
const { formatDateTime, formatNumber, truncateText } = useFormat();

const loading = ref(false);
const error = ref<string | null>(null);
const data = ref<AuditLogResponse | null>(null);

const filterDays = ref<number>(30);
const filterActor = ref('');
const filterAction = ref('');
const page = ref(1);
const pageSize = 50;

const expandedIds = ref<Set<string>>(new Set());

let reqGen = 0;
let debounceTimer: ReturnType<typeof setTimeout> | null = null;

const coverage = computed(() => data.value?.coverage ?? null);
const isPartialCoverage = computed(() =>
  Boolean(coverage.value && (coverage.value.rotated_truncated || coverage.value.status === 'partial')),
);
const items = computed<AdminAuditItem[]>(() => data.value?.items ?? []);
const total = computed(() => data.value?.total ?? 0);
const totalPages = computed(() => Math.max(1, Math.ceil(total.value / pageSize)));

const hasActiveFilters = computed(() =>
  Boolean(filterActor.value.trim() || filterAction.value.trim() || filterDays.value !== 30),
);

function hasDetails(row: AdminAuditItem): boolean {
  return Boolean(
    row.diff && (row.diff.before !== undefined || row.diff.after !== undefined)
      ? true
      : row.detail && row.detail.length > 60,
  );
}

function isExpanded(id: string): boolean {
  return expandedIds.value.has(id);
}

function toggleExpand(id: string): void {
  const next = new Set(expandedIds.value);
  if (next.has(id)) {
    next.delete(id);
  } else {
    next.add(id);
  }
  expandedIds.value = next;
}

function stringifyVal(val: unknown): string {
  if (val === undefined) return '—';
  if (typeof val === 'string') return val;
  try {
    return JSON.stringify(val, null, 2);
  } catch {
    return String(val);
  }
}

function formatInlineSummary(row: AdminAuditItem): string {
  if (row.detail) return truncateText(row.detail, 76);
  if (row.diff) {
    const parts: string[] = [];
    if (row.diff.before !== undefined) {
      parts.push(`before=${truncateText(JSON.stringify(row.diff.before), 36)}`);
    }
    if (row.diff.after !== undefined) {
      parts.push(`after=${truncateText(JSON.stringify(row.diff.after), 36)}`);
    }
    if (parts.length > 0) return parts.join(' → ');
  }
  return '—';
}

function formatFullDetail(row: AdminAuditItem): string {
  const blocks: string[] = [];
  if (row.operation_id) blocks.push(`operation_id: ${row.operation_id}`);
  if (row.phase) blocks.push(`phase: ${row.phase}`);
  if (row.detail) blocks.push(`detail:\n${row.detail}`);
  if (row.diff) {
    if (row.diff.before !== undefined) {
      blocks.push(`before:\n${stringifyVal(row.diff.before)}`);
    }
    if (row.diff.after !== undefined) {
      blocks.push(`after:\n${stringifyVal(row.diff.after)}`);
    }
  }
  return blocks.join('\n\n') || '无附加变更详情';
}

async function fetchAudits(): Promise<void> {
  const gen = ++reqGen;
  loading.value = true;
  error.value = null;
  try {
    const res = await getAuditLogs({
      days: filterDays.value,
      actor: filterActor.value.trim() || undefined,
      action: filterAction.value.trim() || undefined,
      page: page.value,
      page_size: pageSize,
    });
    if (gen !== reqGen) return;
    data.value = res;
  } catch (err) {
    if (gen !== reqGen) return;
    error.value = formatApiError(err, '获取管理变更审计日志失败');
  } finally {
    if (gen === reqGen) {
      loading.value = false;
    }
  }
}

function scheduleFetch(resetPage = true): void {
  if (resetPage) page.value = 1;
  if (debounceTimer !== null) clearTimeout(debounceTimer);
  debounceTimer = setTimeout(() => {
    debounceTimer = null;
    void fetchAudits();
  }, 280);
}

function immediateFetch(resetPage = true): void {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  if (resetPage) page.value = 1;
  void fetchAudits();
}

function resetFilters(): void {
  filterDays.value = 30;
  filterActor.value = '';
  filterAction.value = '';
  immediateFetch(true);
}

function goToPage(next: number): void {
  const clamped = Math.min(totalPages.value, Math.max(1, next));
  if (clamped === page.value) return;
  page.value = clamped;
  immediateFetch(false);
}

onMounted(() => {
  void fetchAudits();
});

onBeforeUnmount(() => {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  reqGen += 1;
});
</script>

<template>
  <div class="stack">
    <NoticeBanner v-if="isPartialCoverage && coverage" tone="warn">
      <span>
        日志覆盖提示：{{ coverage.label }}
        <template v-if="coverage.earliest_ts">
          （最早记录 {{ formatDateTime(coverage.earliest_ts) }}）
        </template>
      </span>
    </NoticeBanner>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="immediateFetch(false)">重试</button>
      </template>
    </NoticeBanner>

    <section class="panel">
      <div class="panel-head">
        <div class="stack-xs">
          <h2>管理变更审计（admin_audit.log）</h2>
          <span class="muted text-sm">
            独立于 mcp.log 持久化记录授权、轮换、删除、GC 与任务派发，绝不记录明文凭据
          </span>
        </div>
        <div class="flex">
          <select
            v-model.number="filterDays"
            aria-label="变更审计时间范围"
            @change="immediateFetch(true)"
          >
            <option :value="7">近 7 天</option>
            <option :value="30">近 30 天</option>
            <option :value="90">近 90 天</option>
          </select>
          <input
            v-model="filterActor"
            type="text"
            class="w-120"
            placeholder="操作者"
            aria-label="按操作者筛选"
            @input="scheduleFetch(true)"
            @keyup.enter="immediateFetch(true)"
          />
          <input
            v-model="filterAction"
            type="text"
            class="w-140"
            placeholder="动作名"
            aria-label="按动作筛选"
            @input="scheduleFetch(true)"
            @keyup.enter="immediateFetch(true)"
          />
          <button
            v-if="hasActiveFilters"
            type="button"
            class="btn-link"
            @click="resetFilters"
          >
            重置
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading"
            @click="immediateFetch(false)"
          >
            <AppIcon name="refresh" size="sm" />
            <span>{{ loading ? '加载中…' : '刷新' }}</span>
          </button>
        </div>
      </div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>时间</th>
              <th>操作者</th>
              <th>动作</th>
              <th>目标</th>
              <th>结果</th>
              <th>关联任务</th>
              <th>变更摘要</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && items.length === 0">
              <td colspan="7" class="empty-state">正在加载管理变更审计…</td>
            </tr>
            <tr v-else-if="items.length === 0">
              <td colspan="7" class="empty-state">当前条件下暂无管理变更记录</td>
            </tr>
            <template v-for="row in items" :key="row.id">
              <tr>
                <td class="mono subtle num whitespace-nowrap">{{ formatDateTime(row.ts) }}</td>
                <td class="mono whitespace-nowrap">{{ row.actor || '—' }}</td>
                <td class="mono whitespace-nowrap"><strong>{{ row.action }}</strong></td>
                <td class="mono muted truncate max-w-200">{{ row.target || '—' }}</td>
                <td class="whitespace-nowrap">
                  <StatusBadge v-if="row.ok === true" tone="success">成功</StatusBadge>
                  <StatusBadge v-else-if="row.ok === false" tone="error">拒绝/失败</StatusBadge>
                  <StatusBadge v-else tone="info">
                    {{ row.phase === 'accepted' ? '已受理' : '进行中' }}
                  </StatusBadge>
                </td>
                <td class="mono whitespace-nowrap">
                  <button
                    v-if="row.task_id"
                    type="button"
                    class="btn-link mono"
                    @click="openTaskDetailDrawer(row.task_id)"
                  >
                    {{ row.task_id }}
                  </button>
                  <span v-else class="subtle">—</span>
                </td>
                <td class="mono muted text-sm">
                  <div class="flex-nowrap">
                    <span class="truncate max-w-340">{{ formatInlineSummary(row) }}</span>
                    <button
                      v-if="hasDetails(row)"
                      type="button"
                      class="btn-link shrink-0"
                      @click="toggleExpand(row.id)"
                    >
                      {{ isExpanded(row.id) ? '收起' : '详情' }}
                    </button>
                  </div>
                </td>
              </tr>
              <tr v-if="isExpanded(row.id)" class="detail-expand-row">
                <td colspan="7">
                  <CodeViewer :content="formatFullDetail(row)" wrap />
                </td>
              </tr>
            </template>
          </tbody>
        </table>
      </div>

      <div class="panel-foot row">
        <span class="muted text-sm num">
          共 {{ formatNumber(total) }} 条记录 · 第 {{ page }} / {{ totalPages }} 页
        </span>
        <div class="flex">
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading || page <= 1"
            @click="goToPage(page - 1)"
          >
            上一页
          </button>
          <button
            type="button"
            class="btn btn-sm"
            :disabled="loading || page >= totalPages"
            @click="goToPage(page + 1)"
          >
            下一页
          </button>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.max-w-200 {
  max-width: 200px;
}

.detail-expand-row td {
  background: var(--surface-subtle);
  padding: 12px 16px;
}

.panel-foot {
  padding: 10px 16px;
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
}
</style>
