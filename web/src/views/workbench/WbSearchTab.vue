<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { formatApiError, invokeAdminTool } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SegmentedControl from '@/components/ui/SegmentedControl.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useToast } from '@/composables/useToast';
import type { ElkEnvInfo, ElkLogRow, ElkSearchToolResult } from '@/types/api';
import type { SegmentedOption, StatusTone } from '@/types/ui';

const props = defineProps<{
  environments: ElkEnvInfo[];
  defaultEnv: string;
  env: string;
  isProd: boolean;
  prodConfirmed: boolean;
  ensureProdConfirmed: (actionLabel?: string) => Promise<boolean>;
}>();

const emit = defineEmits<{
  (e: 'update:env', value: string): void;
  (e: 'jump-trace', payload: { traceId: string; env: string }): void;
  (
    e: 'jump-locate',
    payload: { env: string; host?: string; stack: string; timestamp?: string },
  ): void;
}>();

const { formatDurationMs, formatNumber } = useFormat();
const { showToast, copyText } = useToast();

type TimeWindow = '15m' | '1h' | '24h';
type LevelFilter = 'ALL' | 'ERROR,WARN' | 'ERROR';
type RelatedMode = 'auto' | 'merge' | 'off';

const TIME_OPTIONS: SegmentedOption<TimeWindow>[] = [
  { value: '15m', label: '15m' },
  { value: '1h', label: '1h' },
  { value: '24h', label: '24h' },
];

const LEVEL_OPTIONS: SegmentedOption<LevelFilter>[] = [
  { value: 'ALL', label: '全部' },
  { value: 'ERROR,WARN', label: 'ERROR/WARN' },
  { value: 'ERROR', label: '仅 ERROR' },
];

const since = ref<TimeWindow>('15m');
const level = ref<LevelFilter>('ERROR,WARN');
const query = ref('');
const showAdvFilters = ref(false);

const host = ref('');
const service = ref('');
const related = ref<RelatedMode>('auto');
const size = ref<number>(50);
const allowSlow = ref(false);
const rawSource = ref(false);
const indexOverride = ref('');

const loading = ref(false);
const searchError = ref<string | null>(null);
const result = ref<ElkSearchToolResult | null>(null);
const lastEnv = ref('');
const expandedIdx = ref<number | null>(null);
const queryInputRef = ref<HTMLInputElement | null>(null);

function filterByHost(hostName: string): void {
  host.value = hostName;
  showAdvFilters.value = true;
  showToast(`已填入 Host 筛选条件：${hostName}`);
}

function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof HTMLElement)) return false;
  if (target.isContentEditable) return true;
  const tag = target.tagName;
  return tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT';
}

function onGlobalKeydown(e: KeyboardEvent): void {
  if (e.key !== '/' || e.metaKey || e.ctrlKey || e.altKey) return;
  if (isEditableTarget(e.target)) return;
  const input = queryInputRef.value;
  if (!input || !input.offsetParent) return;
  e.preventDefault();
  input.focus();
  input.select();
}

onMounted(() => {
  document.addEventListener('keydown', onGlobalKeydown);
});

onBeforeUnmount(() => {
  document.removeEventListener('keydown', onGlobalKeydown);
});

const advActiveCount = computed(() => {
  let count = 0;
  if (host.value.trim()) count += 1;
  if (service.value.trim()) count += 1;
  if (related.value !== 'auto') count += 1;
  if (size.value !== 50) count += 1;
  if (allowSlow.value) count += 1;
  if (rawSource.value) count += 1;
  if (indexOverride.value.trim()) count += 1;
  return count;
});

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

function toggleRow(idx: number): void {
  expandedIdx.value = expandedIdx.value === idx ? null : idx;
}

function formatRowSource(row: ElkLogRow): string {
  const raw = row.source as unknown;
  if (typeof raw === 'string' && raw.trim()) {
    return raw;
  }
  if (raw && typeof raw === 'object') {
    try {
      return JSON.stringify(raw, null, 2);
    } catch {
      return String(raw);
    }
  }
  return JSON.stringify(
    {
      time: row.time,
      timestamp: row.timestamp,
      level: row.level,
      host: row.host,
      trace: row.trace,
      message: row.message,
      ...(row.columns ? { columns: row.columns } : {}),
    },
    null,
    2,
  );
}

function hasRawSource(row: ElkLogRow): boolean {
  const raw = row.source as unknown;
  if (typeof raw === 'string') return raw.trim().length > 0;
  return Boolean(raw && typeof raw === 'object');
}

function extractRelatedIndexAlias(note: string): string | null {
  const idxEq = note.match(/index=([A-Za-z0-9_.*-]+)/);
  if (idxEq && idxEq[1]) return idxEq[1];
  const cnMatch = note.match(/关联索引\s*([A-Za-z0-9_-]+)/);
  if (cnMatch && cnMatch[1]) return cnMatch[1];
  return null;
}

function isRelatedNote(note: string): boolean {
  return (
    note.includes('关联索引') ||
    note.includes('related=merge') ||
    note.includes('index=')
  );
}

function resetAdvFilters(): void {
  host.value = '';
  service.value = '';
  related.value = 'auto';
  size.value = 50;
  allowSlow.value = false;
  rawSource.value = false;
  indexOverride.value = '';
}

async function runSearch(overrides?: {
  related?: RelatedMode;
  index?: string;
}): Promise<void> {
  if (overrides?.related !== undefined) {
    related.value = overrides.related;
  }
  if (overrides?.index !== undefined) {
    indexOverride.value = overrides.index;
  }

  const ok = await props.ensureProdConfirmed('日志检索');
  if (!ok) return;

  const clampedSize = Math.min(500, Math.max(1, Math.round(Number(size.value) || 50)));
  size.value = clampedSize;

  const args: Record<string, unknown> = {
    since: since.value,
    size: clampedSize,
    related: related.value,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;
  if (level.value !== 'ALL') args.level = level.value;
  if (query.value.trim()) args.query = query.value.trim();
  if (host.value.trim()) args.host = host.value.trim();
  if (service.value.trim()) args.service = service.value.trim();
  if (indexOverride.value.trim()) args.index = indexOverride.value.trim();
  if (allowSlow.value) args.allow_slow = true;
  if (rawSource.value) args.json = true;

  loading.value = true;
  searchError.value = null;
  expandedIdx.value = null;

  try {
    const res = await invokeAdminTool<ElkSearchToolResult>('elk_search', args);
    result.value = res;
    lastEnv.value = props.env || props.defaultEnv;
    showToast(
      `检索完成：命中 ${formatNumber(res.total)} 条（${formatDurationMs(res.took)}）`,
    );
  } catch (err) {
    const msg = formatApiError(err, 'ELK 日志检索失败');
    searchError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    loading.value = false;
  }
}
</script>

<template>
  <div class="stack">
    <form class="search-bar" @submit.prevent="runSearch()">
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

      <SegmentedControl v-model="since" :options="TIME_OPTIONS" compact />
      <SegmentedControl v-model="level" :options="LEVEL_OPTIONS" compact />

      <div class="search-input-wrap">
        <span class="subtle flex-nowrap">
          <AppIcon name="search" size="sm" />
        </span>
        <input
          ref="queryInputRef"
          v-model="query"
          type="text"
          class="mono"
          placeholder="输入关键词或 Lucene 查询（按 / 聚焦）..."
          @keydown.ctrl.enter.prevent="runSearch()"
          @keydown.meta.enter.prevent="runSearch()"
        />
      </div>

      <button
        type="button"
        class="btn btn-sm"
        :class="{ 'btn-primary': showAdvFilters }"
        @click="showAdvFilters = !showAdvFilters"
      >
        <AppIcon name="sliders" size="sm" />
        <span>筛选{{ advActiveCount ? ` (${advActiveCount})` : '' }}</span>
      </button>

      <button type="submit" class="btn btn-primary" :disabled="loading || !env">
        {{ loading ? '搜索中...' : '搜索' }}
      </button>
    </form>

    <div v-if="showAdvFilters" class="panel panel-pad stack">
      <div class="grid-4">
        <div class="field">
          <label class="field-label" for="wb-search-host">Host / Pod</label>
          <input
            id="wb-search-host"
            v-model="host"
            type="text"
            class="mono"
            placeholder="如 order-gateway*"
          />
        </div>
        <div class="field">
          <label class="field-label" for="wb-search-service">Service</label>
          <input
            id="wb-search-service"
            v-model="service"
            type="text"
            class="mono"
            placeholder="可选应用名"
          />
        </div>
        <div class="field">
          <label class="field-label" for="wb-search-related">关联索引策略</label>
          <select id="wb-search-related" v-model="related">
            <option value="auto">auto（自动提醒）</option>
            <option value="merge">merge（合并展示）</option>
            <option value="off">off（仅默认索引）</option>
          </select>
        </div>
        <div class="field">
          <label class="field-label" for="wb-search-size">返回条数 (size)</label>
          <input
            id="wb-search-size"
            v-model.number="size"
            type="number"
            class="mono"
            min="1"
            max="500"
          />
        </div>
      </div>

      <div class="row">
        <div class="flex gap-4">
          <div class="flex gap-2">
            <label class="field-label whitespace-nowrap" for="wb-search-index">指定索引</label>
            <input
              id="wb-search-index"
              v-model="indexOverride"
              type="text"
              class="mono w-170"
              placeholder="留空用默认索引"
            />
          </div>
          <label class="check-label">
            <input v-model="allowSlow" type="checkbox" />
            <span>允许慢查询 (allow_slow)</span>
          </label>
          <label class="check-label">
            <input v-model="rawSource" type="checkbox" />
            <span>附带脱敏原始字段 (_source)</span>
          </label>
        </div>

        <button
          v-if="advActiveCount > 0"
          type="button"
          class="btn-link"
          @click="resetAdvFilters"
        >
          重置筛选
        </button>
      </div>
    </div>

    <NoticeBanner v-if="searchError" tone="error">
      {{ searchError }}
    </NoticeBanner>

    <template v-if="result && result.notes.length > 0">
      <NoticeBanner
        v-for="(note, nIdx) in result.notes"
        :key="nIdx"
        tone="warn"
      >
        <span class="wb-note-text">{{ note }}</span>
        <template v-if="isRelatedNote(note)" #actions>
          <button
            v-if="extractRelatedIndexAlias(note)"
            type="button"
            class="btn btn-sm"
            :disabled="loading"
            @click="runSearch({ index: extractRelatedIndexAlias(note) || '' })"
          >
            仅看 {{ extractRelatedIndexAlias(note) }}
          </button>
          <button
            v-if="related !== 'merge'"
            type="button"
            class="btn btn-sm"
            :disabled="loading"
            @click="runSearch({ related: 'merge', index: '' })"
          >
            合并时间轴
          </button>
          <button
            v-if="indexOverride.trim()"
            type="button"
            class="btn btn-sm btn-ghost"
            :disabled="loading"
            @click="runSearch({ index: '', related: 'auto' })"
          >
            恢复默认索引
          </button>
        </template>
      </NoticeBanner>
    </template>

    <section class="panel">
      <div class="panel-head">
        <div class="flex">
          <h2>检索结果</h2>
          <span v-if="result" class="mono subtle num text-sm">
            env={{ lastEnv }} · 索引 {{ result.index || '—' }} · 命中
            {{ formatNumber(result.total) }} 条（展示 {{ result.rows.length }}）·
            {{ formatDurationMs(result.took) }}
          </span>
        </div>
        <span class="subtle text-xs">点击日志行展开堆栈与原始字段</span>
      </div>

      <div v-if="loading" class="empty-state">
        正在查询 ELK 日志...
      </div>

      <div v-else-if="!result" class="empty-state">
        设置查询条件后点击「搜索」，即可检索日志明细并一键追踪链路或定位源码。
      </div>

      <div v-else-if="result.rows.length === 0" class="empty-state">
        当前条件下未命中日志，可尝试扩大时间窗口、切换日志级别或检查关联索引策略。
      </div>

      <div v-else>
        <div
          v-for="(row, idx) in result.rows"
          :key="`${row.timestamp || row.time}-${idx}`"
          class="panel-list-item clickable wb-log-row"
          @click="toggleRow(idx)"
        >
          <div class="row w-full gap-2">
            <div class="flex flex-1 min-w-0 gap-2">
              <span class="mono subtle num text-sm whitespace-nowrap">
                {{ row.time || row.timestamp || '—' }}
              </span>
              <StatusBadge :tone="levelTone(row.level)">
                {{ row.level || 'INFO' }}
              </StatusBadge>
              <span
                v-if="row.host"
                class="mono muted truncate wb-host-chip"
                :title="row.host"
              >
                {{ row.host }}
              </span>
              <button
                v-if="row.trace"
                type="button"
                class="btn-link mono"
                @click.stop="emit('jump-trace', { traceId: row.trace, env: lastEnv })"
              >
                {{ row.trace }}
              </button>
            </div>

            <div class="flex shrink-0" @click.stop>
              <button
                v-if="row.trace"
                type="button"
                class="btn btn-sm btn-ghost"
                @click="emit('jump-trace', { traceId: row.trace, env: lastEnv })"
              >
                查链路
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
                定位源码 →
              </button>
            </div>
          </div>

          <div
            class="mono wb-log-msg"
            :class="{ 'wb-log-msg-collapsed': expandedIdx !== idx }"
          >
            {{ row.message || '（空消息）' }}
          </div>

          <div v-if="expandedIdx === idx" class="stack-sm mt-1 w-full" @click.stop>
            <div v-if="row.host" class="flex">
              <button
                type="button"
                class="btn btn-sm btn-ghost"
                @click="filterByHost(row.host)"
              >
                仅看该 Host ({{ row.host }})
              </button>
            </div>
            <div v-if="row.stack" class="stack-xs">
              <div class="row">
                <span class="muted text-xs font-medium">异常堆栈</span>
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

            <div class="stack-xs">
              <div class="row">
                <span class="muted text-xs font-medium">
                  {{
                    hasRawSource(row)
                      ? '原始 _source（已脱敏）'
                      : '日志字段摘要（勾选筛选中的 _source 可查看完整原始文档）'
                  }}
                </span>
                <button
                  type="button"
                  class="btn btn-sm btn-ghost"
                  @click="copyText(formatRowSource(row), ' JSON')"
                >
                  <AppIcon name="copy" size="sm" />
                  <span>复制 JSON</span>
                </button>
              </div>
              <CodeViewer :content="formatRowSource(row)" wrap />
            </div>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>

<style scoped>
.wb-log-row {
  flex-direction: column;
  align-items: stretch;
  gap: 8px;
}

.wb-host-chip {
  font-size: 12px;
  max-width: 240px;
}

.wb-log-msg {
  font-size: 12px;
  color: var(--fg-secondary);
  word-break: break-word;
  white-space: pre-wrap;
}

.wb-log-msg-collapsed {
  display: -webkit-box;
  -webkit-box-orient: vertical;
  -webkit-line-clamp: 4;
  overflow: hidden;
}

.wb-note-text {
  white-space: pre-wrap;
  word-break: break-word;
}
</style>
