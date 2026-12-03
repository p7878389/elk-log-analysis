<script setup lang="ts">
import { computed } from 'vue';
import MetricBarList from '@/components/charts/MetricBarList.vue';
import StackedBar from '@/components/ui/StackedBar.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import type { OverviewCalls24hData, OverviewResponse, WorktreeState } from '@/types/api';
import type { ChartTone, MetricBarItem, StackedBarSegment, StatusTone } from '@/types/ui';

const props = defineProps<{
  overview: OverviewResponse | null;
  callsData: OverviewCalls24hData | null;
  callsLoading: boolean;
  writeEnabled: boolean;
  writeHint: string;
}>();

const emit = defineEmits<{
  (e: 'open-gc'): void;
}>();

const { navigate } = useNav();
const { formatBytes, formatDurationMs, formatNumber, formatRelativeTime } = useFormat();

/* Column 1: Top 8 Tools */
function toolTone(tool: string): ChartTone {
  if (tool.startsWith('elk_')) return 'chart-1';
  if (tool.startsWith('code_')) return 'chart-2';
  return 'chart-3';
}

const topToolItems = computed<MetricBarItem[]>(() =>
  (props.callsData?.by_tool ?? []).slice(0, 8).map((item) => ({
    key: item.tool,
    label: item.tool,
    subLabel: `均耗时 ${formatDurationMs(item.avg_ms)}`,
    value: item.total ?? 0,
    valueText: `${formatNumber(item.total)} 次`,
    failCount: item.fail ?? 0,
    tone: toolTone(item.tool),
    clickable: true,
  })),
);

/* Column 2: Active Members & Prod Calls */
const membersSummary = computed(() => props.overview?.members_summary ?? null);

const topUserItems = computed<MetricBarItem[]>(() =>
  (props.callsData?.by_user ?? []).slice(0, 8).map((u) => {
    const prodCalls = u.prod_calls ?? 0;
    return {
      key: u.user,
      label: u.user || 'anonymous',
      subLabel: u.last_ts ? `最近 ${formatRelativeTime(u.last_ts)}` : undefined,
      value: u.total ?? 0,
      valueText: `${formatNumber(u.total)} 次`,
      badge: prodCalls > 0 ? `生产 ${formatNumber(prodCalls)}` : undefined,
      badgeTone: prodCalls > 0 ? 'error' : undefined,
      failCount: u.fail ?? 0,
      tone: prodCalls > 0 ? 'error' : 'chart-2',
      clickable: true,
    };
  }),
);

/* Column 3: ELK Connectivity Wall & Storage Composition */
const elkSnap = computed(() => props.overview?.snapshots?.elk_connectivity ?? null);
const elkItems = computed(() => elkSnap.value?.data?.items ?? []);

const storageSnap = computed(() => props.overview?.snapshots?.storage ?? null);
const storageData = computed(() => storageSnap.value?.data ?? null);

const volumeSegments = computed<StackedBarSegment[]>(() => {
  const d = storageData.value;
  if (!d) return [];
  const v = d.volumes ?? {};
  const indexBytes = v['工作树索引'] ?? d.worktrees_index_bytes ?? 0;
  const codeBytes = v['工作树源码'] ?? d.worktrees_code_bytes ?? 0;
  const repoBytes = v['主仓库'] ?? d.repos_bytes ?? 0;
  const logBytes = v['索引任务及日志'] ?? 0;
  const toolsBytes = (v['GitNexus 工具卷'] ?? 0) + (v['GitNexus 注册表'] ?? 0);

  const segments: StackedBarSegment[] = [
    { key: 'index', label: 'GitNexus 索引', value: indexBytes, tone: 'chart-1' },
    { key: 'source', label: 'Worktree 源码', value: codeBytes, tone: 'chart-2' },
    { key: 'repos', label: '/repos 主仓库', value: repoBytes, tone: 'chart-5' },
    { key: 'logs', label: '日志与运行时', value: logBytes, tone: 'chart-4' },
    { key: 'tools', label: '工具卷与注册表', value: toolsBytes, tone: 'chart-3' },
  ];
  return segments.filter((seg) => seg.value > 0);
});

const reclaimableBytes = computed(() => storageData.value?.reclaimable_bytes ?? 0);
const expiredCount = computed(() => storageData.value?.expired_count ?? 0);
const topWorktrees = computed(() => (storageData.value?.top_worktrees ?? []).slice(0, 4));

function worktreeTone(state: WorktreeState, expired: boolean): StatusTone {
  if (expired) return 'warning';
  if (state === 'fresh') return 'success';
  if (state === 'building') return 'info';
  if (state === 'failed' || state === 'missing') return 'error';
  if (state === 'stale' || state === 'residue') return 'warning';
  return 'muted';
}
</script>

<template>
  <div class="grid-3">
    <!-- Column 1: Top 8 MCP Tools -->
    <section class="panel">
      <div class="panel-head">
        <h2>热门 MCP 工具 Top 8</h2>
        <span class="subtle text-xs">调用量 · 均耗时</span>
      </div>
      <div class="panel-pad">
        <MetricBarList
          compact
          :items="topToolItems"
          :empty-text="callsLoading ? '正在统计工具调用...' : '当前窗口暂无工具调用'"
          @select="navigate('audit', { auditTab: 'calls' })"
        />
      </div>
    </section>

    <!-- Column 2: Active Team Members & Prod Queries -->
    <section class="panel">
      <div class="panel-head">
        <h2>团队活跃成员 &amp; 生产查询</h2>
        <button
          v-if="membersSummary"
          type="button"
          class="btn btn-sm btn-ghost"
          title="前往成员管理"
          @click="navigate('system', { systemTab: 'members' })"
        >
          <StatusBadge num>
            启用 {{ membersSummary.enabled }}/{{ membersSummary.total }} · 生产 {{ membersSummary.prod }}
          </StatusBadge>
        </button>
        <button
          v-else
          type="button"
          class="btn btn-sm btn-ghost"
          @click="navigate('system', { systemTab: 'members' })"
        >
          成员 →
        </button>
      </div>
      <div class="panel-pad">
        <MetricBarList
          compact
          :items="topUserItems"
          :empty-text="callsLoading ? '正在统计成员调用...' : '当前窗口暂无成员调用'"
          @select="navigate('audit', { auditTab: 'calls' })"
        />
      </div>
    </section>

    <!-- Column 3: ELK Probe Matrix & Storage Composition -->
    <section class="panel">
      <div class="panel-head">
        <h2>ELK 环境探测 &amp; 存储构成</h2>
        <button
          type="button"
          class="btn btn-sm btn-ghost"
          @click="navigate('system', { systemTab: 'envs' })"
        >
          环境 →
        </button>
      </div>

      <div class="panel-pad stack-sm">
        <!-- ELK Connectivity Matrix -->
        <div v-if="!elkSnap || elkSnap.status === 'unprobed'" class="empty-state empty-state-compact">
          <span>正在探测非生产 ELK 环境...</span>
        </div>
        <div v-else-if="elkItems.length === 0" class="empty-state empty-state-compact">
          <span>暂无已配置的 ELK 环境</span>
        </div>
        <div v-else class="env-matrix-grid">
          <button
            v-for="item in elkItems"
            :key="item.env"
            type="button"
            class="env-tile env-tile-btn"
            :title="item.detail"
            @click="navigate('system', { systemTab: 'envs' })"
          >
            <div class="env-tile-head">
              <span class="env-tile-name mono truncate">
                {{ item.env }}
                <span v-if="item.default" class="subtle text-2xs font-normal">默认</span>
              </span>
              <StatusDot
                :tone="item.production ? 'warning' : item.status === 'ok' ? 'success' : 'error'"
              />
            </div>
            <div class="env-tile-meta">
              <template v-if="item.production">
                <span class="text-warning">生产保护</span>
                <span class="subtle">不探活</span>
              </template>
              <template v-else-if="item.status === 'ok'">
                <span class="text-success">正常</span>
                <span v-if="typeof item.ms === 'number'" class="mono num">{{ item.ms }}ms</span>
              </template>
              <template v-else>
                <span class="text-error truncate">异常</span>
                <span v-if="typeof item.ms === 'number'" class="mono num">{{ item.ms }}ms</span>
              </template>
            </div>
          </button>
        </div>

        <!-- Storage Volumes & Top Worktrees -->
        <div class="border-t pt-2-5 mt-1 stack-sm">
          <div class="row">
            <h3>存储卷构成 &amp; 大体积 Worktree</h3>
            <button
              type="button"
              class="btn-link text-xs"
              @click="navigate('storage')"
            >
              存储详情 →
            </button>
          </div>

          <template v-if="volumeSegments.length > 0">
            <StackedBar
              size="md"
              :segments="volumeSegments"
              aria-label="存储卷占用分布"
            />
            <div class="volume-legend">
              <span
                v-for="seg in volumeSegments"
                :key="seg.key"
                class="volume-legend-item"
              >
                <span class="legend-dot" :class="`bg-${seg.tone}`" aria-hidden="true" />
                <span>{{ seg.label }}</span>
                <span class="mono num">{{ formatBytes(seg.value) }}</span>
              </span>
            </div>
          </template>
          <div v-else class="muted text-xs">
            {{ storageSnap?.status === 'unprobed' ? '正在采集存储卷占用...' : '暂无存储卷统计数据' }}
          </div>

          <div v-if="reclaimableBytes > 0" class="reclaim-bar">
            <span class="truncate">
              可回收过期缓存 <strong class="mono num">{{ formatBytes(reclaimableBytes) }}</strong>
              <template v-if="expiredCount > 0">（{{ expiredCount }} 项）</template>
            </span>
            <button
              type="button"
              class="btn-link btn-link-warning shrink-0"
              :disabled="!writeEnabled"
              :title="!writeEnabled ? writeHint || '当前处于只读模式' : undefined"
              @click="emit('open-gc')"
            >
              立即 GC →
            </button>
          </div>

          <div v-if="topWorktrees.length > 0" class="worktree-mini-list">
            <div
              v-for="wt in topWorktrees"
              :key="wt.name"
              class="worktree-mini-row"
            >
              <div class="flex gap-1-5 min-w-0 flex-1">
                <span class="mono truncate" :title="wt.name">{{ wt.name }}</span>
                <StatusBadge :tone="worktreeTone(wt.state, wt.expired)">
                  {{ wt.expired ? '已过期' : wt.state }}
                </StatusBadge>
              </div>
              <span class="mono muted num shrink-0">
                {{ wt.idle_days }}d · {{ formatBytes(wt.size) }}
              </span>
            </div>
          </div>
          <div v-else class="muted text-xs">
            {{ storageSnap?.status === 'unprobed' ? '等待 Worktree 目录统计...' : '暂无缓存 Worktree 目录' }}
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
