<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { formatApiError, getCallsLogs } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import FilterChip from '@/components/ui/FilterChip.vue';
import KpiCard from '@/components/ui/KpiCard.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StackedBar from '@/components/ui/StackedBar.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import type {
  CallItem,
  CallsLogQuery,
  CallsLogResponse,
} from '@/types/api';
import type { StatusTone } from '@/types/ui';
import type { CallsWindowOption } from './AuditView.vue';

const props = defineProps<{
  window: CallsWindowOption;
}>();

const { openCallDetailDrawer } = useDrawer();
const { formatDateTime, formatDurationMs, formatNumber, formatPercent } = useFormat();

const loading = ref(false);
const error = ref<string | null>(null);
const data = ref<CallsLogResponse | null>(null);

const filterUser = ref('');
const filterTool = ref('');
const filterEnv = ref('');
const filterCat = ref('');
const filterOnlyFail = ref(false);
const page = ref(1);
const pageSize = 50;

let reqGen = 0;
let debounceTimer: ReturnType<typeof setTimeout> | null = null;

const coverage = computed(() => data.value?.coverage ?? null);
const isPartialCoverage = computed(() =>
  Boolean(coverage.value && (coverage.value.rotated_truncated || coverage.value.status === 'partial')),
);
const summary = computed(() => data.value?.summary ?? null);
const topTools = computed(() => (data.value?.by_tool ?? []).slice(0, 6));
const maxToolTotal = computed(() =>
  topTools.value.reduce((m, item) => Math.max(m, item.total), 1),
);
const topCats = computed(() => (data.value?.by_cat ?? []).slice(0, 6));
const topUsers = computed(() => (data.value?.by_user ?? []).slice(0, 6));
const items = computed<CallItem[]>(() => data.value?.items ?? []);
const filteredTotal = computed(() => data.value?.filtered_total ?? 0);
const totalPages = computed(() => Math.max(1, Math.ceil(filteredTotal.value / pageSize)));

const envOptions = computed<string[]>(() => {
  const set = new Set<string>(['dev', 'test', 'prod']);
  for (const row of items.value) {
    if (row.env) set.add(row.env);
  }
  if (filterEnv.value) set.add(filterEnv.value);
  return Array.from(set);
});

const hasActiveFilters = computed(() =>
  Boolean(
    filterUser.value.trim() ||
      filterTool.value.trim() ||
      filterEnv.value ||
      filterCat.value ||
      filterOnlyFail.value,
  ),
);

function catTone(cat?: string): StatusTone {
  if (!cat) return 'error';
  const low = cat.toLowerCase();
  if (
    low.includes('timeout') ||
    low.includes('gitnexus') ||
    low.includes('error') ||
    low.includes('internal') ||
    low.includes('auth') ||
    low.includes('forbidden')
  ) {
    return 'error';
  }
  if (low.includes('guard') || low.includes('limit') || low.includes('warn') || low.includes('slow')) {
    return 'warning';
  }
  return 'default';
}

function formatCallSummary(row: CallItem): string {
  if (row.err) return row.err;
  const parts: string[] = [];
  if (row.ref_trace_id) parts.push(`trace=${row.ref_trace_id}`);
  if (row.ref_host) parts.push(`host=${row.ref_host}`);
  if (row.ref_repo) parts.push(`repo=${row.ref_repo}`);
  if (row.args && row.args.length > 0) parts.push(`args: ${row.args.join(', ')}`);
  if (row.where) parts.push(row.where);
  return parts.join(' · ') || '—';
}

function buildQuery(): CallsLogQuery {
  const q: CallsLogQuery = {
    page: page.value,
    page_size: pageSize,
  };
  if (props.window === '24h') {
    q.hours = 24;
  } else if (props.window === '30d') {
    q.days = 30;
  } else {
    q.days = 7;
  }
  if (filterUser.value.trim()) q.user = filterUser.value.trim();
  if (filterTool.value.trim()) q.tool = filterTool.value.trim();
  if (filterEnv.value) q.env = filterEnv.value;
  if (filterCat.value) q.cat = filterCat.value;
  if (filterOnlyFail.value) q.ok = false;
  return q;
}

async function fetchCalls(): Promise<void> {
  const gen = ++reqGen;
  loading.value = true;
  error.value = null;
  try {
    const res = await getCallsLogs(buildQuery());
    if (gen !== reqGen) return;
    data.value = res;
  } catch (err) {
    if (gen !== reqGen) return;
    error.value = formatApiError(err, '获取 MCP 调用审计日志失败');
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
    void fetchCalls();
  }, 280);
}

function immediateFetch(resetPage = true): void {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
  if (resetPage) page.value = 1;
  void fetchCalls();
}

function toggleToolFilter(tool: string): void {
  filterTool.value = filterTool.value === tool ? '' : tool;
  immediateFetch(true);
}

function toggleCatFilter(cat: string): void {
  if (filterCat.value === cat) {
    filterCat.value = '';
  } else {
    filterCat.value = cat;
    filterOnlyFail.value = true;
  }
  immediateFetch(true);
}

function toggleUserFilter(user: string): void {
  filterUser.value = filterUser.value === user ? '' : user;
  immediateFetch(true);
}

function resetFilters(): void {
  filterUser.value = '';
  filterTool.value = '';
  filterEnv.value = '';
  filterCat.value = '';
  filterOnlyFail.value = false;
  immediateFetch(true);
}

function goToPage(next: number): void {
  const clamped = Math.min(totalPages.value, Math.max(1, next));
  if (clamped === page.value) return;
  page.value = clamped;
  immediateFetch(false);
}

watch(
  () => props.window,
  () => {
    immediateFetch(true);
  },
);

onMounted(() => {
  void fetchCalls();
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
        日志轮转提示：{{ coverage.label }}
        <template v-if="coverage.earliest_ts">
          （最早记录 {{ formatDateTime(coverage.earliest_ts) }}）
        </template>
        ，下方指标仅统计现存日志，未覆盖日期不计为零。
      </span>
    </NoticeBanner>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="immediateFetch(false)">重试</button>
      </template>
    </NoticeBanner>

    <div class="grid-4">
      <KpiCard
        :label="isPartialCoverage ? '总调用（现存）' : '总调用'"
        :value="summary ? formatNumber(summary.total) : '—'"
        :sub="summary ? `成功 ${formatNumber(summary.ok)} 次` : '统计加载中'"
      />
      <KpiCard
        label="失败数 / 失败率"
        :value="summary ? formatNumber(summary.fail) : '—'"
        :unit="summary ? formatPercent(summary.fail_rate / 100) : undefined"
        :value-tone="summary && summary.fail > 0 ? 'warning' : 'success'"
        :sub="summary && summary.fail === 0 ? '当前窗口零失败' : '点击下方错误分类可下钻'"
      />
      <KpiCard
        label="平均 / P95 耗时"
        :value="summary ? formatDurationMs(summary.avg_ms) : '—'"
        :unit="summary ? `/ ${formatDurationMs(summary.p95_ms)}` : undefined"
        sub="所有已记录工具调用响应延迟"
      />
      <KpiCard
        label="运行时自愈"
        :value="summary ? formatNumber(summary.healed_total) : '—'"
        :value-tone="summary && summary.healed_total > 0 ? 'info' : 'default'"
        sub="自动索引修复与降级重试命中"
      />
    </div>

    <div class="grid-3">
      <section class="panel panel-pad stack-sm">
        <div class="row">
          <h3>工具调用排行</h3>
          <span class="subtle text-xs">点击按工具筛选</span>
        </div>
        <div v-if="topTools.length === 0" class="empty-state">暂无工具调用记录</div>
        <div v-else class="stack-sm">
          <button
            v-for="item in topTools"
            :key="item.tool"
            type="button"
            class="analytics-row"
            :class="{ active: filterTool === item.tool }"
            @click="toggleToolFilter(item.tool)"
          >
            <div class="row mono text-sm w-full">
              <span class="truncate">{{ item.tool }}</span>
              <span class="muted num shrink-0">
                {{ formatNumber(item.total) }}
                <span v-if="item.fail > 0" class="text-warning">({{ item.fail }} 败)</span>
              </span>
            </div>
            <StackedBar
              size="sm"
              :segments="[
                {
                  key: item.tool,
                  label: `${item.tool}: ${item.total}`,
                  value: item.total,
                  tone: filterTool === item.tool ? 'info' : 'chart-1',
                },
              ]"
              :total="maxToolTotal"
              :aria-label="`${item.tool} 调用占比`"
            />
          </button>
        </div>
      </section>

      <section class="panel panel-pad stack-sm">
        <div class="row">
          <h3>失败错误分类</h3>
          <span class="subtle text-xs">点击按分类筛选</span>
        </div>
        <div v-if="topCats.length === 0" class="empty-state">当前窗口无失败分类</div>
        <div v-else class="stack-xs">
          <button
            v-for="item in topCats"
            :key="item.cat"
            type="button"
            class="analytics-inline-row"
            :class="{ active: filterCat === item.cat }"
            @click="toggleCatFilter(item.cat)"
          >
            <span class="mono text-sm truncate">{{ item.cat }}</span>
            <StatusBadge :tone="catTone(item.cat)" num>
              {{ formatNumber(item.count) }}
            </StatusBadge>
          </button>
        </div>
      </section>

      <section class="panel panel-pad stack-sm">
        <div class="row">
          <h3>按成员调用与生产查询</h3>
          <span class="subtle text-xs">点击按成员筛选</span>
        </div>
        <div v-if="topUsers.length === 0" class="empty-state">暂无成员调用数据</div>
        <div v-else class="stack-xs">
          <button
            v-for="u in topUsers"
            :key="u.user"
            type="button"
            class="analytics-inline-row"
            :class="{ active: filterUser === u.user }"
            @click="toggleUserFilter(u.user)"
          >
            <span class="mono text-sm font-medium truncate">{{ u.user }}</span>
            <span class="mono muted num text-sm shrink-0">
              {{ formatNumber(u.total) }} 次 · 生产
              <strong :class="u.prod_calls > 0 ? 'text-error' : 'subtle'">
                {{ formatNumber(u.prod_calls) }}
              </strong>
            </span>
          </button>
        </div>
      </section>
    </div>

    <section class="panel">
      <div class="panel-head">
        <div class="flex">
          <input
            v-model="filterUser"
            type="text"
            class="w-120"
            placeholder="成员名"
            aria-label="按成员名筛选"
            @input="scheduleFetch(true)"
            @keyup.enter="immediateFetch(true)"
          />
          <input
            v-model="filterTool"
            type="text"
            class="w-140"
            placeholder="工具名"
            aria-label="按工具名筛选"
            @input="scheduleFetch(true)"
            @keyup.enter="immediateFetch(true)"
          />
          <select
            v-model="filterEnv"
            aria-label="按环境筛选"
            @change="immediateFetch(true)"
          >
            <option value="">全部环境</option>
            <option v-for="env in envOptions" :key="env" :value="env">{{ env }}</option>
          </select>
          <label class="check-label">
            <input
              v-model="filterOnlyFail"
              type="checkbox"
              @change="immediateFetch(true)"
            />
            仅看失败
          </label>
          <FilterChip
            v-if="filterCat"
            active
            mono
            @click="toggleCatFilter(filterCat)"
          >
            cat={{ filterCat }} ✕
          </FilterChip>
          <button
            v-if="hasActiveFilters"
            type="button"
            class="btn-link"
            @click="resetFilters"
          >
            重置
          </button>
        </div>
        <div class="flex">
          <span class="subtle text-xs">点击任意行在右侧查看详情与排障入口</span>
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
              <th>成员</th>
              <th>工具</th>
              <th>环境</th>
              <th>结果</th>
              <th>耗时</th>
              <th>摘要</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && items.length === 0">
              <td colspan="7" class="empty-state">正在加载调用审计日志…</td>
            </tr>
            <tr v-else-if="items.length === 0">
              <td colspan="7" class="empty-state">当前筛选条件下暂无调用记录</td>
            </tr>
            <tr
              v-for="row in items"
              :key="row.id"
              class="clickable"
              @click="openCallDetailDrawer(row.id, row)"
            >
              <td class="mono subtle num whitespace-nowrap">{{ formatDateTime(row.ts) }}</td>
              <td class="mono whitespace-nowrap">{{ row.user || '—' }}</td>
              <td class="mono whitespace-nowrap"><strong>{{ row.tool }}</strong></td>
              <td class="mono muted whitespace-nowrap">{{ row.env || '—' }}</td>
              <td class="whitespace-nowrap">
                <StatusBadge
                  v-if="row.ok && row.healed && row.healed.length > 0"
                  tone="info"
                >
                  自愈
                </StatusBadge>
                <StatusBadge v-else-if="row.ok" tone="success">ok</StatusBadge>
                <StatusBadge v-else :tone="catTone(row.cat)">
                  {{ row.cat || 'fail' }}
                </StatusBadge>
              </td>
              <td class="mono muted num whitespace-nowrap">{{ formatDurationMs(row.ms) }}</td>
              <td class="muted truncate max-w-340">{{ formatCallSummary(row) }}</td>
            </tr>
          </tbody>
        </table>
      </div>

      <div class="panel-foot row">
        <span class="muted text-sm num">
          共 {{ formatNumber(filteredTotal) }} 条记录 · 第 {{ page }} / {{ totalPages }} 页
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
.analytics-row {
  display: flex;
  flex-direction: column;
  gap: 4px;
  width: 100%;
  padding: 5px 6px;
  margin: 0 -6px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.12s, border-color 0.12s;
}

.analytics-row:hover {
  background: var(--surface-hover);
}

.analytics-row.active {
  background: var(--surface-subtle);
  border-color: var(--border-strong);
}

.analytics-inline-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 8px;
  width: 100%;
  padding: 5px 6px;
  margin: 0 -6px;
  border: 1px solid transparent;
  border-radius: var(--radius-sm);
  background: transparent;
  color: inherit;
  font-family: inherit;
  text-align: left;
  cursor: pointer;
  transition: background 0.12s, border-color 0.12s;
}

.analytics-inline-row:hover {
  background: var(--surface-hover);
}

.analytics-inline-row.active {
  background: var(--surface-subtle);
  border-color: var(--border-strong);
}

.panel-foot {
  padding: 10px 16px;
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
}
</style>
