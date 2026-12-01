<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatApiError, invokeAdminTool } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useToast } from '@/composables/useToast';
import type { ElkEnvInfo, ElkSearchToolResult } from '@/types/api';
import type { StatusTone, WorkbenchTraceHandoff } from '@/types/ui';

const props = defineProps<{
  environments: ElkEnvInfo[];
  defaultEnv: string;
  env: string;
  envsLoaded: boolean;
  isProd: boolean;
  prodConfirmed: boolean;
  ensureProdConfirmed: (actionLabel?: string) => Promise<boolean>;
  handoff: WorkbenchTraceHandoff | null;
}>();

const emit = defineEmits<{
  (e: 'update:env', value: string): void;
  (
    e: 'jump-locate',
    payload: { env: string; host?: string; stack: string; timestamp?: string },
  ): void;
  (e: 'handoff-consumed'): void;
}>();

const { formatDurationMs, formatNumber } = useFormat();
const { showToast, copyText } = useToast();

type TraceWindowOption = '15m' | '1h' | '6h' | '24h' | '7d' | 'audit';

interface AuditWindowRange {
  since?: string;
  until?: string;
  estimated: boolean;
}

const traceId = ref('');
const windowMode = ref<TraceWindowOption>('1h');
const auditWindow = ref<AuditWindowRange | null>(null);

const loading = ref(false);
const traceError = ref<string | null>(null);
const result = ref<ElkSearchToolResult | null>(null);
const lastEnv = ref('');
const lastTraceId = ref('');
const expandedIdx = ref<number | null>(null);

const shortNotes = computed(() =>
  (result.value?.notes ?? []).filter((n) => !n.includes('\n')),
);

const multilineNotes = computed(() =>
  (result.value?.notes ?? []).filter((n) => n.includes('\n')),
);

function envOptionLabel(item: ElkEnvInfo): string {
  const tags: string[] = [];
  if (item.name === props.defaultEnv) tags.push('默认');
  if (item.production) tags.push('生产');
  return tags.length ? `${item.name} (${tags.join(' · ')})` : item.name;
}

function onEnvChange(event: Event): void {
  const target = event.target as HTMLSelectElement;
  emit('update:env', target.value);
}

function levelTone(lv: string): StatusTone {
  const upper = (lv || '').toUpperCase();
  if (upper.includes('ERR') || upper.includes('FATAL')) return 'error';
  if (upper.includes('WARN')) return 'warning';
  if (upper.includes('INFO')) return 'info';
  return 'default';
}

function tlDotClass(lv: string): string {
  const upper = (lv || '').toUpperCase();
  if (upper.includes('ERR') || upper.includes('FATAL')) return 'err';
  if (upper.includes('WARN')) return 'warn';
  if (upper.includes('INFO')) return 'info';
  return '';
}

function toggleStack(idx: number): void {
  expandedIdx.value = expandedIdx.value === idx ? null : idx;
}

async function runTrace(): Promise<void> {
  const trimmed = traceId.value.trim();
  if (!trimmed) {
    showToast('请输入 Trace ID', { tone: 'error' });
    return;
  }

  const ok = await props.ensureProdConfirmed('链路追踪');
  if (!ok) return;

  const args: Record<string, unknown> = {
    trace_id: trimmed,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;

  if (windowMode.value === 'audit' && auditWindow.value) {
    if (auditWindow.value.since) args.since = auditWindow.value.since;
    if (auditWindow.value.until) args.until = auditWindow.value.until;
  } else {
    args.since = windowMode.value === 'audit' ? '1h' : windowMode.value;
  }

  loading.value = true;
  traceError.value = null;
  expandedIdx.value = null;

  try {
    const res = await invokeAdminTool<ElkSearchToolResult>('elk_trace', args);
    result.value = res;
    lastEnv.value = props.env || props.defaultEnv;
    lastTraceId.value = trimmed;
    showToast(
      `链路追踪完成：命中 ${formatNumber(res.total)} 条（${formatDurationMs(res.took)}）`,
    );
  } catch (err) {
    const msg = formatApiError(err, 'ELK 链路追踪失败');
    traceError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    loading.value = false;
  }
}

const autoRunPending = ref(false);

watch(
  () => props.handoff,
  (incoming) => {
    if (!incoming) return;
    traceId.value = incoming.traceId || '';
    if (incoming.windowSince || incoming.windowUntil) {
      auditWindow.value = {
        since: incoming.windowSince,
        until: incoming.windowUntil,
        estimated: Boolean(incoming.windowEstimated),
      };
      windowMode.value = 'audit';
    } else {
      auditWindow.value = null;
      if (windowMode.value === 'audit') {
        windowMode.value = '1h';
      }
    }
    emit('handoff-consumed');
    autoRunPending.value = Boolean(traceId.value.trim());
  },
  { immediate: true },
);

watch(
  [autoRunPending, () => props.envsLoaded],
  ([shouldRun, loaded]) => {
    if (!shouldRun || !loaded) return;
    autoRunPending.value = false;
    if (!traceId.value.trim()) return;
    const likelyProd =
      props.isProd ||
      (props.environments.length === 0 && props.env.toLowerCase().includes('prod'));
    if (!likelyProd || props.prodConfirmed) {
      void runTrace();
    } else {
      showToast('已带入生产环境 Trace ID，请确认生产查询后点击「追踪链路」');
    }
  },
  { immediate: true },
);
</script>

<template>
  <div class="stack">
    <form class="search-bar" @submit.prevent="runTrace">
      <select
        aria-label="ELK 环境"
        :value="env"
        :disabled="environments.length === 0"
        @change="onEnvChange"
      >
        <option v-if="environments.length === 0" value="">加载环境中...</option>
        <option v-for="item in environments" :key="item.name" :value="item.name">
          {{ envOptionLabel(item) }}
        </option>
      </select>

      <div class="search-input-wrap">
        <span class="subtle mono text-xs whitespace-nowrap">Trace ID</span>
        <input
          v-model="traceId"
          type="text"
          class="mono"
          placeholder="输入 traceId..."
        />
      </div>

      <select v-model="windowMode" aria-label="时间窗口">
        <option value="15m">近 15 分钟</option>
        <option value="1h">近 1 小时</option>
        <option value="6h">近 6 小时</option>
        <option value="24h">近 24 小时</option>
        <option value="7d">近 7 天</option>
        <option v-if="auditWindow" value="audit">
          {{ auditWindow.estimated ? '审计窗口 ±15m 估算' : '审计窗口' }}
        </option>
      </select>

      <button type="submit" class="btn btn-primary" :disabled="loading || !env">
        {{ loading ? '追踪中...' : '追踪链路' }}
      </button>
    </form>

    <NoticeBanner v-if="windowMode === 'audit' && auditWindow" tone="info">
      <span class="mono text-sm">
        使用审计上下文时间窗口：{{ auditWindow.since || '—' }} ~ {{ auditWindow.until || 'now' }}
        {{ auditWindow.estimated ? '（±15m 估算）' : '' }}
      </span>
    </NoticeBanner>

    <NoticeBanner v-if="traceError" tone="error">
      {{ traceError }}
    </NoticeBanner>

    <NoticeBanner v-for="(note, i) in shortNotes" :key="`short-${i}`" tone="info">
      {{ note }}
    </NoticeBanner>

    <section class="panel">
      <div class="panel-head">
        <div class="flex">
          <h2 class="mono">{{ lastTraceId || '链路时间轴' }}</h2>
          <template v-if="result">
            <StatusBadge num>命中 {{ formatNumber(result.total) }} 条</StatusBadge>
            <StatusBadge v-if="result.index" tone="info" mono>
              {{ result.index }}
            </StatusBadge>
            <span class="mono subtle num text-xs">
              env={{ lastEnv }} · {{ formatDurationMs(result.took) }}
            </span>
          </template>
        </div>
        <button
          v-if="lastTraceId"
          type="button"
          class="btn btn-sm btn-ghost"
          @click="copyText(lastTraceId, ' Trace ID')"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制 Trace ID</span>
        </button>
      </div>

      <div v-if="loading" class="empty-state">
        正在串联全链路日志...
      </div>

      <div v-else-if="!result" class="empty-state">
        输入 Trace ID 或从「搜日志 / 调用审计」一键带入，按时间正序还原调用链路。
      </div>

      <div v-else-if="result.rows.length === 0" class="empty-state">
        当前时间窗口内未命中该 Trace ID 的日志，可尝试扩大时间窗口（如近 24 小时 / 近 7 天）。
      </div>

      <div v-else class="timeline">
        <div
          v-for="(row, idx) in result.rows"
          :key="`${row.timestamp || row.time}-${idx}`"
          class="tl-item"
        >
          <span class="tl-dot" :class="tlDotClass(row.level)" />
          <div class="row gap-2">
            <div class="flex gap-2 min-w-0">
              <span class="mono subtle num text-sm whitespace-nowrap">
                {{ row.time || row.timestamp || '—' }}
              </span>
              <StatusBadge :tone="levelTone(row.level)">
                {{ row.level || 'INFO' }}
              </StatusBadge>
              <span v-if="row.host" class="mono muted text-sm truncate">
                {{ row.host }}
              </span>
            </div>

            <div class="flex shrink-0">
              <button
                v-if="row.stack"
                type="button"
                class="btn btn-sm btn-ghost"
                @click="toggleStack(idx)"
              >
                {{ expandedIdx === idx ? '收起堆栈' : '查看堆栈' }}
              </button>
              <button
                v-if="row.stack"
                type="button"
                class="btn btn-sm"
                @click="
                  emit('jump-locate', {
                    env: lastEnv,
                    host: row.host || undefined,
                    stack: row.stack,
                    timestamp: row.timestamp || row.time || undefined,
                  })
                "
              >
                定位此行源码 →
              </button>
            </div>
          </div>

          <div class="mono wb-trace-msg">
            {{ row.message || '（空消息）' }}
          </div>

          <div v-if="row.stack && expandedIdx === idx" class="stack-xs mt-1">
            <div class="row">
              <span class="muted text-xs">异常堆栈</span>
              <button
                type="button"
                class="btn btn-sm btn-ghost"
                @click="copyText(row.stack, '堆栈')"
              >
                <AppIcon name="copy" size="sm" />
                <span>复制堆栈</span>
              </button>
            </div>
            <CodeViewer :content="row.stack" wrap />
          </div>
        </div>
      </div>

      <template v-if="multilineNotes.length > 0">
        <div class="panel-head wb-related-head">
          <h3>关联索引与跨链路追踪输出</h3>
          <button
            type="button"
            class="btn btn-sm btn-ghost"
            @click="copyText(multilineNotes.join('\n\n'), '关联追踪输出')"
          >
            <AppIcon name="copy" size="sm" />
            <span>复制</span>
          </button>
        </div>
        <div class="panel-pad stack-sm">
          <CodeViewer
            v-for="(note, mIdx) in multilineNotes"
            :key="`multi-${mIdx}`"
            :content="note"
            wrap
          />
        </div>
      </template>
    </section>
  </div>
</template>

<style scoped>
.wb-trace-msg {
  font-size: 12px;
  color: var(--fg-secondary);
  word-break: break-word;
  white-space: pre-wrap;
}

.wb-related-head {
  border-top: 1px solid var(--border);
  background: var(--surface-subtle);
}
</style>
