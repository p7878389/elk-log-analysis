<script setup lang="ts">
import { computed, ref } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import StatusDot from '@/components/ui/StatusDot.vue';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import type { CallItem, OverviewCalls24hData, OverviewResponse } from '@/types/api';
import type { SegmentedOption, StatusTone } from '@/types/ui';

type FeedTab = 'incidents' | 'slow';

const props = defineProps<{
  overview: OverviewResponse | null;
  loading: boolean;
  callsData: OverviewCalls24hData | null;
  callsLoading: boolean;
  callsError: string | null;
  timeWindow: '24h' | '7d';
  canMutateCode: boolean;
  writeEnabled: boolean;
  writeHint: string;
  mutateCodeTooltip: string;
  syncingRepos: boolean;
  anySnapshotRefreshing: boolean;
  latestCollectedAt: number | string | null;
}>();

const emit = defineEmits<{
  (e: 'sync-repos'): void;
  (e: 'open-gc'): void;
}>();

const { navigate, openOpLog } = useNav();
const { openCallDetailDrawer } = useDrawer();
const { formatClockHM, formatDurationMs, formatDurationSec, formatNumber, formatShortTime } =
  useFormat();

const feedTab = ref<FeedTab>('incidents');

const server = computed(() => props.overview?.server ?? null);
const gitnexus = computed(() => props.overview?.gitnexus ?? null);
const schedulers = computed(() => props.overview?.schedulers ?? null);
const tasksSummary = computed(() => props.overview?.tasks_summary ?? null);

const gitnexusOnline = computed(() => {
  const gn = gitnexus.value;
  return Boolean(gn && gn.enabled && gn.pid && !gn.error);
});

const buildingCount = computed(
  () => props.overview?.snapshots?.storage?.data?.worktree_counts?.building ?? 0,
);

const onDemandCloneCount = computed(() => {
  const clones = schedulers.value?.on_demand_clones;
  return clones ? Object.keys(clones).length : 0;
});

const originProtectionText = computed(() => {
  const s = server.value;
  if (!s) return '';
  if (s.write_enabled) {
    return `同源写保护已就绪 (${s.admin_origin_source})`;
  }
  return '未配置允许写操作的 Origin（只读模式）';
});

const repoSyncSubText = computed(() => {
  const rs = schedulers.value?.repo_sync;
  if (!rs) return '—';
  if (!rs.enabled) return '未配置 GitLab 自动同步（ELK_GITLAB_URL / Token 未就绪）';
  const parts = [`每 ${formatDurationSec(rs.interval_sec)}`];
  if (rs.total_projects && rs.total_projects > 0) parts.push(`托管 ${rs.total_projects} 仓`);
  parts.push(`上次 ${rs.last_finished ? formatClockHM(rs.last_finished) : '暂无'}`);
  parts.push(`下次 ${rs.next_run ? formatClockHM(rs.next_run) : '—'}`);
  return parts.join(' · ');
});

const recentIncidents = computed<CallItem[]>(() => props.callsData?.recent_incidents ?? []);
const slowCalls = computed<CallItem[]>(() => props.callsData?.slow_calls ?? []);

const feedTabOptions = computed<SegmentedOption<FeedTab>[]>(() => [
  { value: 'incidents', label: '异常与自愈', badge: recentIncidents.value.length },
  { value: 'slow', label: '慢调用 (>20s)', badge: slowCalls.value.length },
]);

const activeFeedItems = computed<CallItem[]>(() =>
  feedTab.value === 'incidents' ? recentIncidents.value : slowCalls.value,
);

function incidentDotTone(item: CallItem): StatusTone {
  if (!item.ok) {
    if (item.cat === 'prod_guard' || item.cat === 'slow_guard') return 'warning';
    return 'error';
  }
  if (feedTab.value === 'slow') {
    return item.ms >= 30_000 ? 'error' : 'warning';
  }
  return 'info';
}

function incidentBadgeTone(item: CallItem): StatusTone {
  if (!item.ok) {
    if (item.cat === 'prod_guard' || item.cat === 'slow_guard') return 'warning';
    return 'error';
  }
  if (item.healed && item.healed.length > 0) return 'info';
  if (feedTab.value === 'slow') return 'warning';
  return 'info';
}

function incidentBadgeText(item: CallItem): string {
  if (item.ok && item.healed && item.healed.length > 0) return '自愈';
  if (!item.ok) return item.cat || '失败';
  if (feedTab.value === 'slow') return '慢调用';
  return '正常';
}

function incidentSummary(item: CallItem): string {
  if (item.err) return item.err;
  if (item.healed && item.healed.length > 0) {
    const first = item.healed[0];
    if (typeof first === 'string') return `运行时自愈：${first}`;
    if (first && typeof first === 'object') {
      const text =
        (typeof first.reason === 'string' && first.reason) ||
        (typeof first.action === 'string' && first.action) ||
        (typeof first.message === 'string' && first.message) ||
        JSON.stringify(first);
      return `运行时自愈：${text}`;
    }
    return `运行时自愈 ${item.healed.length} 项`;
  }
  if (item.args && item.args.length > 0) {
    return `参数：${item.args.join(', ')}`;
  }
  return '点击查看完整调用详情';
}
</script>

<template>
  <div class="grid-split">
    <!-- Left Panel: Core Processes & Schedulers -->
    <section class="panel">
      <div class="panel-head">
        <div class="flex gap-2">
          <h2>核心进程与后台调度</h2>
          <StatusBadge
            v-if="tasksSummary && (tasksSummary.running > 0 || tasksSummary.queued > 0)"
            tone="info"
            dot
            pulse
            num
          >
            运行 {{ tasksSummary.running }} / 排队 {{ tasksSummary.queued }}
          </StatusBadge>
          <StatusBadge v-else-if="tasksSummary" num>
            24h 完成 {{ formatNumber(tasksSummary.success_24h) }}
            <template v-if="tasksSummary.failed_24h > 0">
              · 失败 {{ formatNumber(tasksSummary.failed_24h) }}
            </template>
          </StatusBadge>
        </div>
        <span class="subtle mono num text-xs">
          {{
            anySnapshotRefreshing
              ? '后台快照刷新中...'
              : latestCollectedAt
                ? `快照更新于 ${formatShortTime(latestCollectedAt)}`
                : '等待快照'
          }}
        </span>
      </div>

      <div v-if="loading && !overview" class="empty-state">
        正在加载核心进程与后台调度状态...
      </div>

      <div v-else-if="overview && server && gitnexus && schedulers">
        <!-- 1. elk-mcp HTTP Server -->
        <div class="panel-list-item">
          <div class="stack-xs flex-1 min-w-0">
            <div class="flex gap-1-5">
              <strong>{{ server.name || 'elk-mcp' }} HTTP Server</strong>
              <span class="mono subtle text-xs">
                v{{ server.version }} · pid {{ server.pid }}
              </span>
            </div>
            <div class="muted text-sm truncate">
              <span class="mono">{{ server.host }}:{{ server.port }}</span>
              · {{ originProtectionText }}
            </div>
          </div>
          <StatusBadge
            :tone="server.code_stale ? 'warning' : 'success'"
            dot
          >
            {{ server.code_stale ? '待重启' : '运行中' }}
          </StatusBadge>
        </div>

        <!-- 2. Managed GitNexus MCP -->
        <div class="panel-list-item">
          <div class="stack-xs flex-1 min-w-0">
            <div class="flex gap-1-5">
              <strong>托管 GitNexus MCP</strong>
              <span v-if="gitnexus.pid" class="mono subtle text-xs">
                pid {{ gitnexus.pid }}
              </span>
              <StatusBadge
                v-if="!gitnexus.enabled"
                tone="muted"
              >
                未启用
              </StatusBadge>
              <StatusBadge
                v-else-if="!gitnexusOnline"
                tone="error"
                dot
              >
                离线
              </StatusBadge>
            </div>
            <div class="muted text-sm truncate">
              <template v-if="!gitnexus.enabled">
                未启用托管 GitNexus 子进程
              </template>
              <template v-else>
                <span class="mono">
                  {{ gitnexus.port ? `127.0.0.1:${gitnexus.port}` : '端口待分配' }}
                </span>
                · 重启 {{ gitnexus.restarts }} 次
                <span v-if="gitnexus.error" class="text-error">
                  · {{ gitnexus.error }}
                </span>
              </template>
            </div>
          </div>
          <button
            type="button"
            class="btn btn-sm btn-ghost shrink-0"
            @click="openOpLog('gitnexus-mcp.log')"
          >
            日志 →
          </button>
        </div>

        <!-- 3. GitLab Repo Sync -->
        <div class="panel-list-item">
          <div class="stack-xs flex-1 min-w-0">
            <div class="flex gap-1-5">
              <strong>GitLab 仓库同步</strong>
              <StatusBadge
                v-if="schedulers.repo_sync?.running"
                tone="info"
                dot
                pulse
              >
                同步中
              </StatusBadge>
              <StatusBadge
                v-else-if="schedulers.repo_sync?.last_error"
                tone="error"
              >
                上次失败
              </StatusBadge>
            </div>
            <div class="muted text-sm truncate">
              {{ repoSyncSubText }}
            </div>
            <div
              v-if="schedulers.repo_sync?.last_error"
              class="text-error text-xs truncate"
            >
              {{ schedulers.repo_sync.last_error }}
            </div>
          </div>
          <button
            type="button"
            class="btn btn-sm shrink-0"
            :disabled="
              !canMutateCode ||
              syncingRepos ||
              Boolean(schedulers.repo_sync?.running) ||
              !schedulers.repo_sync?.enabled
            "
            :title="
              !schedulers.repo_sync?.enabled
                ? '未配置 GitLab 自动同步'
                : mutateCodeTooltip || undefined
            "
            @click="emit('sync-repos')"
          >
            立即同步
          </button>
        </div>

        <!-- 4. Worktree Auto Refresh -->
        <div class="panel-list-item">
          <div class="stack-xs flex-1 min-w-0">
            <strong>Worktree 自动刷新</strong>
            <div class="muted text-sm truncate">
              <template v-if="!schedulers.worktree_refresh?.enabled">
                未启用后台自动刷新
              </template>
              <template v-else>
                每 {{ formatDurationSec(schedulers.worktree_refresh.interval_sec) }}
                ·
                {{
                  buildingCount > 0
                    ? `正在构建 ${buildingCount} 个索引`
                    : '当前无进行中构建'
                }}
                <template v-if="onDemandCloneCount > 0">
                  · 按需克隆任务 {{ onDemandCloneCount }} 个
                </template>
              </template>
            </div>
          </div>
          <StatusBadge
            v-if="buildingCount > 0"
            tone="info"
            dot
            pulse
          >
            构建中
          </StatusBadge>
          <StatusBadge
            v-else-if="schedulers.worktree_refresh?.enabled"
            tone="success"
            dot
          >
            已启用
          </StatusBadge>
          <StatusBadge v-else tone="muted">
            未启用
          </StatusBadge>
        </div>

        <!-- 5. Idle Space GC -->
        <div class="panel-list-item">
          <div class="stack-xs flex-1 min-w-0">
            <strong>闲置空间 GC</strong>
            <div class="muted text-sm truncate">
              分支 {{ schedulers.gc?.branch_days ?? '—' }} 天 / 精确提交
              {{ schedulers.gc?.exact_days ?? '—' }} 天 · 租约保护
              {{ formatDurationSec(schedulers.gc?.lease_sec) }}
            </div>
          </div>
          <button
            type="button"
            class="btn btn-sm btn-ghost text-warning shrink-0"
            :disabled="!writeEnabled"
            :title="!writeEnabled ? writeHint || '当前处于只读模式' : undefined"
            @click="emit('open-gc')"
          >
            清理 →
          </button>
        </div>
      </div>

      <div v-else class="empty-state">
        暂无进程与调度摘要数据
      </div>
    </section>

    <!-- Right Panel: Recent Incidents & Self-healing / Slow Calls Top -->
    <section class="panel">
      <div class="panel-head">
        <SegmentedControl
          v-model="feedTab"
          :options="feedTabOptions"
          compact
        />
        <button
          type="button"
          class="btn btn-sm btn-ghost"
          @click="navigate('audit', { auditTab: 'calls' })"
        >
          全部调用审计 →
        </button>
      </div>

      <div v-if="callsError && !callsData" class="panel-pad">
        <NoticeBanner tone="error">
          {{ callsError }}
        </NoticeBanner>
      </div>

      <div
        v-else-if="callsLoading && !callsData"
        class="empty-state"
      >
        正在汇总{{ timeWindow === '7d' ? '近 7d' : '近 24h' }}调用异常与慢调用...
      </div>

      <div v-else-if="activeFeedItems.length === 0" class="empty-state">
        <span class="empty-icon" aria-hidden="true">
          <AppIcon name="audit" size="md" />
        </span>
        <span>
          {{
            feedTab === 'incidents'
              ? `近 ${timeWindow} 无失败调用或运行时自愈动态`
              : `近 ${timeWindow} 无超过 20s 的慢调用记录`
          }}
        </span>
      </div>

      <div v-else>
        <div
          v-for="item in activeFeedItems"
          :key="item.id"
          class="panel-list-item clickable"
          @click="openCallDetailDrawer(item.id, item)"
        >
          <div class="stack-xs flex-1 min-w-0">
            <div class="flex gap-1-5">
              <StatusDot :tone="incidentDotTone(item)" />
              <span class="mono font-semibold">{{ item.tool }}</span>
              <span class="subtle mono text-xs">
                {{ item.user || 'anonymous' }} · {{ item.env || 'default' }}
              </span>
              <StatusBadge :tone="incidentBadgeTone(item)">
                {{ incidentBadgeText(item) }}
              </StatusBadge>
            </div>
            <div class="muted truncate text-sm">
              {{ incidentSummary(item) }}
            </div>
          </div>
          <div class="stack-xs text-right shrink-0">
            <span class="mono subtle num text-xs">{{ formatShortTime(item.ts) }}</span>
            <span
              class="mono num"
              :class="feedTab === 'slow' ? 'text-warning text-xs font-semibold' : 'muted text-2xs'"
            >
              {{ formatDurationMs(item.ms) }}
            </span>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
