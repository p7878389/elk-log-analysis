<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatApiError, invokeAdminTool } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import FilterChip from '@/components/ui/FilterChip.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type {
  ElkAggBucket,
  ElkAggToolResult,
  ElkEnvInfo,
  ElkFieldsToolResult,
  ElkIndexInfo,
  ElkIndicesToolResult,
  TextToolResult,
} from '@/types/api';
import type { KeyValueItem, StatusTone, WorkbenchAdvTab } from '@/types/ui';

const props = defineProps<{
  environments: ElkEnvInfo[];
  defaultEnv: string;
  env: string;
  isProd: boolean;
  prodConfirmed: boolean;
  ensureProdConfirmed: (actionLabel?: string) => Promise<boolean>;
  active: boolean;
}>();

const emit = defineEmits<{
  (e: 'update:env', value: string): void;
}>();

const { user } = useAuth();
const { workbenchAdvTab, setWorkbenchAdvTab } = useNav();
const { formatNumber } = useFormat();
const { showToast, copyText } = useToast();

const ADV_TABS: Array<{ id: WorkbenchAdvTab; label: string }> = [
  { id: 'agg', label: '聚合趋势 (elk_agg)' },
  { id: 'indices', label: '索引与字段 (indices / fields)' },
  { id: 'dsl', label: '只读 Query DSL' },
  { id: 'services', label: '服务映射测试 (code_services)' },
];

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

/* ==================== 1. Agg (elk_agg) ==================== */
const aggField = ref('host.name.keyword');
const aggInterval = ref('5m');
const aggSince = ref('1h');
const aggLevel = ref('ERROR');
const aggQuery = ref('');
const aggTop = ref<number>(10);
const aggLoading = ref(false);
const aggError = ref<string | null>(null);
const aggResult = ref<ElkAggToolResult | null>(null);

interface TopItem {
  label: string;
  count: number;
}

const aggTopItems = computed<TopItem[]>(() => {
  const res = aggResult.value;
  if (!res || !res.buckets.length) return [];
  if (!res.trend) {
    return res.buckets.map((b) => ({ label: b.label, count: b.count }));
  }
  const totals = new Map<string, number>();
  for (const b of res.buckets) {
    if (!b.top) continue;
    for (const t of b.top) {
      totals.set(t.label, (totals.get(t.label) ?? 0) + t.count);
    }
  }
  return Array.from(totals.entries())
    .map(([label, count]) => ({ label, count }))
    .sort((a, b) => b.count - a.count)
    .slice(0, Math.max(1, aggTop.value || 10));
});

const aggMaxTop = computed(() =>
  aggTopItems.value.reduce((max, item) => Math.max(max, item.count), 0),
);

const aggTrendBuckets = computed<ElkAggBucket[]>(() => {
  const res = aggResult.value;
  if (!res || !res.trend) return [];
  return res.buckets;
});

function topBarWidth(count: number): number {
  const max = aggMaxTop.value;
  if (max <= 0 || count <= 0) return 0;
  return Math.max(12, Math.round((count / max) * 1000));
}

const TREND_W = 560;
const TREND_H = 180;
const TREND_PAD_L = 40;
const TREND_PAD_R = 12;
const TREND_PAD_T = 14;
const TREND_PAD_B = 28;
const TREND_PLOT_W = TREND_W - TREND_PAD_L - TREND_PAD_R;
const TREND_PLOT_H = TREND_H - TREND_PAD_T - TREND_PAD_B;

interface TrendBarGeom {
  key: string;
  label: string;
  shortLabel: string;
  count: number;
  x: number;
  y: number;
  width: number;
  height: number;
  labelX: number;
  showLabel: boolean;
  isSpike: boolean;
}

const aggTrendMax = computed(() =>
  aggTrendBuckets.value.reduce((m, b) => Math.max(m, b.count), 0),
);

const aggTrendAvg = computed(() => {
  const list = aggTrendBuckets.value;
  if (!list.length) return 0;
  return list.reduce((sum, b) => sum + b.count, 0) / list.length;
});

function compactBucketLabel(raw: string): string {
  const timeMatch = raw.match(/(\d{2}:\d{2})/);
  if (timeMatch && timeMatch[1]) return timeMatch[1];
  return raw.length > 10 ? raw.slice(-10) : raw;
}

const trendBars = computed<TrendBarGeom[]>(() => {
  const list = aggTrendBuckets.value;
  if (!list.length) return [];
  const max = Math.max(aggTrendMax.value, 1);
  const avg = aggTrendAvg.value;
  const count = list.length;
  const slot = TREND_PLOT_W / count;
  const gap = Math.min(6, Math.max(1.5, slot * 0.22));
  const barW = Math.max(2, slot - gap);
  const labelStep = Math.max(1, Math.ceil(count / 6));

  return list.map((b, idx) => {
    const ratio = b.count / max;
    const h = b.count > 0 ? Math.max(3, Math.round(ratio * TREND_PLOT_H)) : 1;
    const x = TREND_PAD_L + idx * slot + gap / 2;
    const y = TREND_PAD_T + (TREND_PLOT_H - h);
    const isSpike = count >= 4 && b.count >= 10 && avg > 0 && b.count > avg * 1.8;
    return {
      key: `${b.label}-${idx}`,
      label: b.label,
      shortLabel: compactBucketLabel(b.label),
      count: b.count,
      x: Math.round(x * 10) / 10,
      y: Math.round(y * 10) / 10,
      width: Math.round(barW * 10) / 10,
      height: h,
      labelX: Math.round((x + barW / 2) * 10) / 10,
      showLabel: idx === 0 || idx === count - 1 || idx % labelStep === 0,
      isSpike,
    };
  });
});

async function runAgg(): Promise<void> {
  const field = aggField.value.trim();
  const interval = aggInterval.value.trim();
  if (!field && !interval) {
    showToast('请至少填写聚合字段（field）或时间间隔（interval）', { tone: 'error' });
    return;
  }

  const ok = await props.ensureProdConfirmed('聚合趋势统计');
  if (!ok) return;

  const args: Record<string, unknown> = {
    since: aggSince.value,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;
  if (field) args.field = field;
  if (interval) args.interval = interval;
  if (aggLevel.value !== 'ALL') args.level = aggLevel.value;
  if (aggQuery.value.trim()) args.query = aggQuery.value.trim();
  const clampedTop = Math.min(50, Math.max(1, Math.round(Number(aggTop.value) || 10)));
  aggTop.value = clampedTop;
  if (field) args.top = clampedTop;

  aggLoading.value = true;
  aggError.value = null;

  try {
    aggResult.value = await invokeAdminTool<ElkAggToolResult>('elk_agg', args);
    showToast(`聚合统计完成：共 ${aggResult.value.buckets.length} 个分桶`);
  } catch (err) {
    const msg = formatApiError(err, '聚合统计失败');
    aggError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    aggLoading.value = false;
  }
}

/* ==================== 2. Indices & Fields ==================== */
const indicesPattern = ref('');
const indicesLimit = ref<number>(50);
const indicesLoading = ref(false);
const indicesError = ref<string | null>(null);
const indicesList = ref<ElkIndexInfo[]>([]);
const indicesLoadedEnv = ref('');

const selectedIndex = ref('');
const fieldsLoading = ref(false);
const fieldsError = ref<string | null>(null);
const fieldsList = ref<Array<[string, string]>>([]);
const fieldSearch = ref('');

const filteredFields = computed(() => {
  const kw = fieldSearch.value.trim().toLowerCase();
  if (!kw) return fieldsList.value;
  return fieldsList.value.filter(
    ([name, type]) =>
      name.toLowerCase().includes(kw) || (type || '').toLowerCase().includes(kw),
  );
});

function healthTone(health: string): StatusTone {
  const h = (health || '').toLowerCase();
  if (h === 'green') return 'success';
  if (h === 'yellow') return 'warning';
  if (h === 'red') return 'error';
  return 'default';
}

function fieldTypeTone(type: string): StatusTone {
  const t = (type || '').toLowerCase();
  if (t === 'keyword' || t === 'date') return 'info';
  return 'default';
}

function formatDocsCount(docs: number | string): string {
  if (typeof docs === 'number') return formatNumber(docs);
  const parsed = Number(docs);
  if (Number.isFinite(parsed) && docs !== '') return formatNumber(parsed);
  return docs || '—';
}

async function loadFields(indexName: string, skipConfirm = false): Promise<void> {
  if (!indexName) return;
  if (!skipConfirm) {
    const ok = await props.ensureProdConfirmed('查询索引字段');
    if (!ok) return;
  }
  selectedIndex.value = indexName;
  fieldsLoading.value = true;
  fieldsError.value = null;

  const args: Record<string, unknown> = {
    index: indexName,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;

  try {
    const res = await invokeAdminTool<ElkFieldsToolResult>('elk_fields', args);
    fieldsList.value = res.fields ?? [];
  } catch (err) {
    fieldsError.value = formatApiError(err, '获取索引字段失败');
    fieldsList.value = [];
  } finally {
    fieldsLoading.value = false;
  }
}

async function loadIndices(): Promise<void> {
  const ok = await props.ensureProdConfirmed('查询索引清单');
  if (!ok) return;

  indicesLoading.value = true;
  indicesError.value = null;

  const args: Record<string, unknown> = {
    limit: indicesLimit.value,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;
  if (indicesPattern.value.trim()) args.pattern = indicesPattern.value.trim();

  try {
    const res = await invokeAdminTool<ElkIndicesToolResult>('elk_indices', args);
    indicesList.value = res.indices ?? [];
    indicesLoadedEnv.value = props.env;
    if (indicesList.value.length > 0) {
      const keep = indicesList.value.find((i) => i.name === selectedIndex.value);
      const nextIdx = keep ? keep.name : indicesList.value[0].name;
      await loadFields(nextIdx, true);
    } else {
      selectedIndex.value = '';
      fieldsList.value = [];
    }
  } catch (err) {
    const msg = formatApiError(err, '获取索引清单失败');
    indicesError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    indicesLoading.value = false;
  }
}

watch(
  () => [props.active, workbenchAdvTab.value, props.env] as const,
  ([isActive, tab, currentEnv]) => {
    if (
      isActive &&
      tab === 'indices' &&
      currentEnv &&
      !props.isProd &&
      indicesLoadedEnv.value !== currentEnv &&
      !indicesLoading.value
    ) {
      void loadIndices();
    }
  },
  { immediate: true },
);

/* ==================== 3. Read-Only Query DSL ==================== */
const DEFAULT_DSL = JSON.stringify(
  {
    size: 20,
    query: {
      bool: {
        filter: [{ term: { level: 'ERROR' } }],
      },
    },
  },
  null,
  2,
);

const dslIndex = ref('');
const dslApi = ref<'_search' | '_count'>('_search');
const dslAllowSlow = ref(false);
const dslBodyText = ref(DEFAULT_DSL);
const dslLoading = ref(false);
const dslError = ref<string | null>(null);
const dslResult = ref('');

const parsedDsl = computed<{ value: Record<string, unknown> | null; error: string | null }>(
  () => {
    const raw = dslBodyText.value.trim();
    if (!raw) {
      return { value: null, error: 'Query DSL 不能为空' };
    }
    try {
      const parsed: unknown = JSON.parse(raw);
      if (!parsed || typeof parsed !== 'object' || Array.isArray(parsed)) {
        return { value: null, error: 'Query DSL 顶层必须是 JSON 对象（{ ... }）' };
      }
      return { value: parsed as Record<string, unknown>, error: null };
    } catch (err) {
      const detail = err instanceof Error ? err.message : '语法错误';
      return { value: null, error: `JSON 语法错误：${detail}` };
    }
  },
);

function formatDslJson(): void {
  if (!parsedDsl.value.value) {
    showToast(parsedDsl.value.error || 'JSON 格式无效', { tone: 'error' });
    return;
  }
  dslBodyText.value = JSON.stringify(parsedDsl.value.value, null, 2);
}

async function runDsl(): Promise<void> {
  if (parsedDsl.value.error || !parsedDsl.value.value) {
    showToast(parsedDsl.value.error || '请修正 JSON 语法错误', { tone: 'error' });
    return;
  }

  const ok = await props.ensureProdConfirmed('执行只读 Query DSL');
  if (!ok) return;

  const args: Record<string, unknown> = {
    api: dslApi.value,
    body: parsedDsl.value.value,
  };
  if (props.env) args.env = props.env;
  if (props.isProd) args.confirm_production = true;
  if (dslIndex.value.trim()) args.index = dslIndex.value.trim();
  if (dslAllowSlow.value) args.allow_slow = true;

  dslLoading.value = true;
  dslError.value = null;

  try {
    const res = await invokeAdminTool<TextToolResult>('elk_query_dsl', args);
    dslResult.value = res.text ?? '';
    showToast(`已通过 dsl_guard 校验并执行 ${dslApi.value}`);
  } catch (err) {
    const msg = formatApiError(err, '执行 Query DSL 失败');
    dslError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    dslLoading.value = false;
  }
}

/* ==================== 4. Service Mapping Test (code_services) ==================== */
type ServiceQueryMode = 'host' | 'service' | 'grep';
const svcMode = ref<ServiceQueryMode>('host');
const svcInput = ref('');
const svcLoading = ref(false);
const svcError = ref<string | null>(null);
const svcResult = ref('');

const hasCodePermission = computed(() => Boolean(user.value?.code));

const parsedPodKv = computed<KeyValueItem[]>(() => {
  const raw = svcInput.value.trim();
  if (!raw || svcMode.value !== 'host') return [];
  const match = raw.match(/^(.+?)-([a-z0-9]{6,10})-([a-z0-9]{5})$/);
  if (!match) {
    return [
      { label: 'Pod 形态', value: '非标准 Deployment Pod（将按应用名 / 映射表匹配）' },
    ];
  }
  return [
    { label: 'Deployment', value: match[1], mono: true },
    { label: 'ReplicaSet', value: `${match[1]}-${match[2]}`, mono: true },
  ];
});

async function runCodeServices(): Promise<void> {
  if (!hasCodePermission.value) {
    showToast('当前账号缺少源码权限（code）', { tone: 'error' });
    return;
  }

  const args: Record<string, unknown> = {};
  if (props.env) args.env = props.env;
  const q = svcInput.value.trim();
  if (q) {
    args[svcMode.value] = q;
  }

  svcLoading.value = true;
  svcError.value = null;

  try {
    const res = await invokeAdminTool<TextToolResult>('code_services', args);
    svcResult.value = res.text ?? '';
    showToast('服务映射查询完成');
  } catch (err) {
    const msg = formatApiError(err, '服务映射测试失败');
    svcError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    svcLoading.value = false;
  }
}
</script>

<template>
  <div class="stack">
    <div class="flex">
      <FilterChip
        v-for="tab in ADV_TABS"
        :key="tab.id"
        :active="workbenchAdvTab === tab.id"
        @click="setWorkbenchAdvTab(tab.id)"
      >
        {{ tab.label }}
      </FilterChip>
    </div>

    <!-- 1. Agg (elk_agg) -->
    <div v-show="workbenchAdvTab === 'agg'" class="stack">
      <form class="search-bar" @submit.prevent="runAgg">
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

        <input
          v-model="aggField"
          type="text"
          class="mono w-170"
          aria-label="聚合字段"
          placeholder="field（如 host.name.keyword）"
        />

        <select v-model="aggInterval" aria-label="时间间隔">
          <option value="">不按时间分桶</option>
          <option value="1m">interval=1m</option>
          <option value="5m">interval=5m</option>
          <option value="15m">interval=15m</option>
          <option value="1h">interval=1h</option>
        </select>

        <select v-model="aggSince" aria-label="时间范围">
          <option value="15m">近 15m</option>
          <option value="1h">近 1h</option>
          <option value="6h">近 6h</option>
          <option value="24h">近 24h</option>
        </select>

        <select v-model="aggLevel" aria-label="日志级别">
          <option value="ALL">全部级别</option>
          <option value="ERROR,WARN">ERROR/WARN</option>
          <option value="ERROR">仅 ERROR</option>
        </select>

        <div class="search-input-wrap">
          <input
            v-model="aggQuery"
            type="text"
            class="mono"
            placeholder="可选 Lucene 过滤条件..."
          />
        </div>

        <button type="submit" class="btn btn-primary" :disabled="aggLoading || !env">
          {{ aggLoading ? '统计中...' : '统计聚合' }}
        </button>
      </form>

      <NoticeBanner v-if="aggError" tone="error">
        {{ aggError }}
      </NoticeBanner>

      <template v-if="aggResult && aggResult.notes.length">
        <NoticeBanner v-for="(note, nIdx) in aggResult.notes" :key="nIdx" tone="info">
          {{ note }}
        </NoticeBanner>
      </template>

      <div v-if="aggLoading" class="panel empty-state">
        正在执行 ELK 聚合统计...
      </div>

      <div v-else-if="!aggResult" class="panel empty-state">
        配置聚合字段（如 <span class="mono">host.name.keyword</span>）或时间分桶间隔后点击「统计聚合」。
      </div>

      <div v-else-if="aggResult.buckets.length === 0" class="panel empty-state">
        当前条件下聚合结果为空（0 个分桶）。
      </div>

      <div
        v-else
        :class="aggTopItems.length && aggTrendBuckets.length ? 'grid-2' : 'stack'"
      >
        <section v-if="aggTopItems.length > 0" class="panel panel-pad stack">
          <div class="row">
            <h2>TopN 分布 · {{ aggField || '聚合项' }}</h2>
            <span class="mono subtle text-xs">近 {{ aggSince }}</span>
          </div>

          <div class="stack-sm">
            <div v-for="(item, idx) in aggTopItems" :key="`${item.label}-${idx}`" class="stack-xs">
              <div class="row mono text-sm">
                <span class="truncate flex-1 min-w-0" :title="item.label">
                  {{ item.label || '（空）' }}
                </span>
                <strong class="num shrink-0">{{ formatNumber(item.count) }}</strong>
              </div>
              <svg
                class="wb-hbar-svg"
                viewBox="0 0 1000 8"
                preserveAspectRatio="none"
                role="img"
                :aria-label="`${item.label}: ${item.count}`"
              >
                <rect
                  x="0"
                  y="0"
                  :width="topBarWidth(item.count)"
                  height="8"
                  rx="4"
                  class="svg-fill-chart-1"
                >
                  <title>{{ item.label }}: {{ formatNumber(item.count) }}</title>
                </rect>
              </svg>
            </div>
          </div>
        </section>

        <section v-if="aggTrendBuckets.length > 0" class="panel panel-pad stack">
          <div class="row">
            <h2>时间趋势分布</h2>
            <span class="mono subtle text-xs">
              interval={{ aggInterval || 'auto' }} · 峰值 {{ formatNumber(aggTrendMax) }}
            </span>
          </div>

          <svg
            class="wb-trend-svg"
            :viewBox="`0 0 ${TREND_W} ${TREND_H}`"
            role="img"
            aria-label="聚合时间趋势柱状图"
          >
            <line
              :x1="TREND_PAD_L"
              :y1="TREND_PAD_T"
              :x2="TREND_W - TREND_PAD_R"
              :y2="TREND_PAD_T"
              class="wb-trend-grid"
            />
            <line
              :x1="TREND_PAD_L"
              :y1="TREND_PAD_T + TREND_PLOT_H / 2"
              :x2="TREND_W - TREND_PAD_R"
              :y2="TREND_PAD_T + TREND_PLOT_H / 2"
              class="wb-trend-grid"
            />
            <line
              :x1="TREND_PAD_L"
              :y1="TREND_PAD_T + TREND_PLOT_H"
              :x2="TREND_W - TREND_PAD_R"
              :y2="TREND_PAD_T + TREND_PLOT_H"
              class="wb-trend-axis"
            />

            <text
              :x="TREND_PAD_L - 6"
              :y="TREND_PAD_T + 4"
              text-anchor="end"
              class="wb-trend-label"
            >
              {{ formatNumber(aggTrendMax) }}
            </text>
            <text
              :x="TREND_PAD_L - 6"
              :y="TREND_PAD_T + TREND_PLOT_H / 2 + 4"
              text-anchor="end"
              class="wb-trend-label"
            >
              {{ formatNumber(Math.round(aggTrendMax / 2)) }}
            </text>
            <text
              :x="TREND_PAD_L - 6"
              :y="TREND_PAD_T + TREND_PLOT_H + 3"
              text-anchor="end"
              class="wb-trend-label"
            >
              0
            </text>

            <rect
              v-for="bar in trendBars"
              :key="bar.key"
              :x="bar.x"
              :y="bar.y"
              :width="bar.width"
              :height="bar.height"
              rx="2"
              :class="bar.isSpike ? 'svg-fill-error' : 'svg-fill-chart-2'"
            >
              <title>{{ bar.label }}: {{ formatNumber(bar.count) }}</title>
            </rect>

            <template v-for="bar in trendBars" :key="`lbl-${bar.key}`">
              <text
                v-if="bar.showLabel"
                :x="bar.labelX"
                :y="TREND_H - 8"
                text-anchor="middle"
                class="wb-trend-label"
              >
                {{ bar.shortLabel }}
              </text>
            </template>
          </svg>
        </section>
      </div>
    </div>

    <!-- 2. Indices & Fields -->
    <div v-show="workbenchAdvTab === 'indices'" class="stack">
      <form class="search-bar" @submit.prevent="loadIndices">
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
          <input
            v-model="indicesPattern"
            type="text"
            class="mono"
            placeholder="索引名或通配（留空使用环境默认 index）..."
          />
        </div>

        <select v-model.number="indicesLimit" aria-label="返回条数">
          <option :value="20">最多 20 条</option>
          <option :value="50">最多 50 条</option>
          <option :value="100">最多 100 条</option>
        </select>

        <button type="submit" class="btn btn-primary" :disabled="indicesLoading || !env">
          <AppIcon name="refresh" size="sm" />
          <span>{{ indicesLoading ? '加载中...' : '加载索引' }}</span>
        </button>
      </form>

      <NoticeBanner v-if="indicesError" tone="error">
        {{ indicesError }}
      </NoticeBanner>

      <div class="grid-2">
        <section class="panel">
          <div class="panel-head">
            <h2>索引清单</h2>
            <span class="subtle text-sm">点选索引查看字段类型</span>
          </div>

          <div v-if="indicesLoading" class="empty-state">
            正在查询索引清单...
          </div>
          <div v-else-if="indicesList.length === 0" class="empty-state">
            {{ isProd && !indicesLoadedEnv ? '生产环境需手动点击「加载索引」并确认。' : '暂无索引数据。' }}
          </div>
          <div v-else class="table-wrap">
            <table>
              <thead>
                <tr>
                  <th>索引名</th>
                  <th>文档数</th>
                  <th>大小</th>
                  <th>健康</th>
                </tr>
              </thead>
              <tbody class="mono num">
                <tr
                  v-for="item in indicesList"
                  :key="item.name"
                  class="clickable"
                  :class="{ 'row-highlight': selectedIndex === item.name }"
                  @click="loadFields(item.name)"
                >
                  <td><strong>{{ item.name }}</strong></td>
                  <td>{{ formatDocsCount(item.docs) }}</td>
                  <td>{{ item.size || '—' }}</td>
                  <td>
                    <StatusBadge :tone="healthTone(item.health)">
                      {{ item.health || '—' }}
                    </StatusBadge>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>

        <section class="panel">
          <div class="panel-head">
            <div class="flex min-w-0">
              <h2 class="mono truncate">{{ selectedIndex || '字段映射' }}</h2>
              <StatusBadge v-if="fieldsList.length" num>
                {{ filteredFields.length }} / {{ fieldsList.length }}
              </StatusBadge>
            </div>
            <input
              v-model="fieldSearch"
              type="text"
              class="mono w-170"
              aria-label="过滤字段"
              placeholder="过滤字段名或类型..."
            />
          </div>

          <NoticeBanner v-if="fieldsError" tone="error" class="wb-inline-notice">
            {{ fieldsError }}
          </NoticeBanner>

          <div v-if="fieldsLoading" class="empty-state">
            正在加载字段映射...
          </div>
          <div v-else-if="!selectedIndex" class="empty-state">
            请在左侧点击任意索引查看其字段定义（elk_fields）。
          </div>
          <div v-else-if="filteredFields.length === 0" class="empty-state">
            无匹配字段。
          </div>
          <div v-else class="table-wrap wb-fields-scroll">
            <table>
              <thead>
                <tr>
                  <th>字段名</th>
                  <th>类型</th>
                </tr>
              </thead>
              <tbody class="mono">
                <tr v-for="[fname, ftype] in filteredFields" :key="`${fname}-${ftype}`">
                  <td>{{ fname }}</td>
                  <td>
                    <StatusBadge :tone="fieldTypeTone(ftype)" mono>
                      {{ ftype || 'unknown' }}
                    </StatusBadge>
                  </td>
                </tr>
              </tbody>
            </table>
          </div>
        </section>
      </div>
    </div>

    <!-- 3. Read-Only Query DSL -->
    <div v-show="workbenchAdvTab === 'dsl'" class="stack">
      <section class="panel panel-pad stack">
        <div class="row">
          <div class="flex">
            <h2>自定义只读 Query DSL</h2>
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
            <input
              v-model="dslIndex"
              type="text"
              class="mono w-170"
              aria-label="目标索引"
              placeholder="目标索引（留空默认）"
            />
            <select v-model="dslApi" aria-label="DSL 接口">
              <option value="_search">_search</option>
              <option value="_count">_count</option>
            </select>
            <label class="check-label">
              <input v-model="dslAllowSlow" type="checkbox" />
              <span>allow_slow</span>
            </label>
          </div>

          <div class="flex">
            <button type="button" class="btn btn-sm" @click="formatDslJson">
              格式化 JSON
            </button>
            <button
              type="button"
              class="btn btn-primary"
              :disabled="dslLoading || Boolean(parsedDsl.error) || !env"
              @click="runDsl"
            >
              {{ dslLoading ? '执行中...' : '执行 DSL' }}
            </button>
          </div>
        </div>

        <textarea
          v-model="dslBodyText"
          rows="9"
          class="mono"
          aria-label="Query DSL JSON"
          @keydown.ctrl.enter.prevent="runDsl"
          @keydown.meta.enter.prevent="runDsl"
        />

        <NoticeBanner v-if="parsedDsl.error" tone="error">
          {{ parsedDsl.error }}
        </NoticeBanner>

        <NoticeBanner v-if="dslError" tone="error">
          {{ dslError }}
        </NoticeBanner>

        <p class="muted text-sm">
          dsl_guard 强制只读（仅允许 <span class="mono">_search</span> /
          <span class="mono">_count</span>）；生产环境自动注入近 15 分钟时间窗口、限制
          <span class="mono">size</span> 与 <span class="mono">timeout</span>。
        </p>
      </section>

      <section v-if="dslResult" class="panel panel-pad stack-sm">
        <div class="row">
          <h3>DSL 执行结果</h3>
          <button
            type="button"
            class="btn btn-sm btn-ghost"
            @click="copyText(dslResult, ' DSL 结果')"
          >
            <AppIcon name="copy" size="sm" />
            <span>复制结果</span>
          </button>
        </div>
        <CodeViewer :content="dslResult" wrap tall />
      </section>
    </div>

    <!-- 4. Service Mapping Test (code_services) -->
    <div v-show="workbenchAdvTab === 'services'" class="stack">
      <section class="panel panel-pad stack">
        <div class="row">
          <h2>Pod / 服务名映射测试 (code_services)</h2>
          <span class="subtle text-xs">只读本地代码仓与服务映射表，不执行 git 操作</span>
        </div>

        <NoticeBanner v-if="!hasCodePermission" tone="warn">
          当前账号未开通源码权限（code），无法调用 code_services。
        </NoticeBanner>

        <form class="search-bar" @submit.prevent="runCodeServices">
          <select
            aria-label="ELK 环境"
            :value="env"
            :disabled="environments.length === 0"
            @change="onEnvChange"
          >
            <option value="">全局映射</option>
            <option v-for="item in environments" :key="item.name" :value="item.name">
              {{ envOptionLabel(item) }}
            </option>
          </select>

          <select v-model="svcMode" aria-label="匹配模式">
            <option value="host">按 K8s Pod / Host</option>
            <option value="service">按应用名 Service</option>
            <option value="grep">过滤清单 Grep</option>
          </select>

          <div class="search-input-wrap">
            <input
              v-model="svcInput"
              type="text"
              class="mono"
              placeholder="输入 K8s Pod 名、服务名或留空列出全部映射..."
            />
          </div>

          <button
            type="submit"
            class="btn btn-primary"
            :disabled="svcLoading || !hasCodePermission"
          >
            {{ svcLoading ? '查询中...' : '查询映射' }}
          </button>
        </form>

        <KeyValueGrid v-if="parsedPodKv.length > 0" :items="parsedPodKv" />

        <NoticeBanner v-if="svcError" tone="error">
          {{ svcError }}
        </NoticeBanner>

        <div v-if="svcResult" class="stack-xs">
          <div class="row">
            <span class="muted text-xs font-medium">code_services 映射输出</span>
            <button
              type="button"
              class="btn btn-sm btn-ghost"
              @click="copyText(svcResult, '映射结果')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制</span>
            </button>
          </div>
          <CodeViewer :content="svcResult" wrap tall />
        </div>

        <p class="muted text-sm">
          匹配顺序：<span class="mono">ELK_&lt;ENV&gt;_SERVICE_MAP</span> /
          <span class="mono">ELK_CODE_SERVICE_MAP</span> → 应用名精确匹配 → 模块目录名 → 前缀变体 → 多段后缀。
        </p>
      </section>
    </div>
  </div>
</template>

<style scoped>
.wb-hbar-svg {
  display: block;
  width: 100%;
  height: 6px;
  border-radius: 999px;
  overflow: hidden;
  background: var(--surface-subtle);
}

.wb-trend-svg {
  display: block;
  width: 100%;
  height: 180px;
}

.wb-trend-grid {
  stroke: var(--border);
  stroke-width: 1;
  stroke-dasharray: 3 3;
}

.wb-trend-axis {
  stroke: var(--border-strong);
  stroke-width: 1;
}

.wb-trend-label {
  fill: var(--subtle);
  font-size: 10px;
  font-family: ui-monospace, "SF Mono", SFMono-Regular, Menlo, Monaco, Consolas, monospace;
}

.wb-fields-scroll {
  max-height: 440px;
  overflow-y: auto;
}

.wb-inline-notice {
  margin: 12px 14px 0;
}
</style>
