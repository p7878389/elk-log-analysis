<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { formatApiError, getCallsLogs } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import KeyValueGrid from '@/components/ui/KeyValueGrid.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type { CallItem } from '@/types/api';
import type { DrawerPayloadMap, KeyValueItem } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['call-detail'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { jumpToTrace, jumpToLocate } = useNav();
const { copyText } = useToast();
const { formatDateTime, formatDurationMs } = useFormat();

const loading = ref(false);
const error = ref<string | null>(null);
const fetchedCall = ref<CallItem | null>(null);

let reqGen = 0;

const call = computed<CallItem | null>(() => props.payload.call ?? fetchedCall.value);

const kvItems = computed<KeyValueItem[]>(() => {
  const c = call.value;
  if (!c) return [];
  const refs = [
    c.ref_trace_id ? `trace=${c.ref_trace_id}` : '',
    c.ref_host ? `host=${c.ref_host}` : '',
    c.ref_repo ? `repo=${c.ref_repo}` : '',
  ]
    .filter(Boolean)
    .join(' · ');

  const rows: KeyValueItem[] = [
    { label: '事件 ID', value: c.id, mono: true },
    { label: '时间', value: formatDateTime(c.ts), mono: true, num: true },
    { label: '调用成员', value: c.user || '—', mono: true },
    { label: '目标环境', value: c.env || '—', mono: true },
    { label: '耗时', value: formatDurationMs(c.ms), mono: true, num: true },
  ];
  if (c.cat) {
    rows.push({ label: '错误分类', value: c.cat, mono: true });
  }
  if (c.where) {
    rows.push({ label: '触发位置', value: c.where, mono: true });
  }
  rows.push({
    label: '参数键名',
    value: c.args && c.args.length > 0 ? c.args.join(', ') : '—',
    mono: true,
  });
  rows.push({
    label: '定位引用',
    value: refs || '无业务引用',
    mono: Boolean(refs),
  });
  return rows;
});

const healedMessages = computed<string[]>(() => {
  const raw = call.value?.healed;
  if (!raw || raw.length === 0) return [];
  return raw.map((entry) => {
    if (typeof entry === 'string') return entry;
    try {
      return JSON.stringify(entry);
    } catch {
      return String(entry);
    }
  });
});

async function loadCallIfNeeded(): Promise<void> {
  if (props.payload.call) {
    fetchedCall.value = null;
    error.value = null;
    loading.value = false;
    return;
  }
  const id = props.payload.callId;
  if (!id) return;
  const gen = ++reqGen;
  loading.value = true;
  error.value = null;
  fetchedCall.value = null;
  try {
    const res = await getCallsLogs({ event_id: id, page_size: 1 });
    if (gen !== reqGen) return;
    const matched = res.items.find((x) => x.id === id) ?? res.items[0] ?? null;
    if (!matched) {
      error.value = `未在现存调用日志中找到事件 ${id}（可能已被日志轮转清理）`;
    } else {
      fetchedCall.value = matched;
    }
  } catch (err) {
    if (gen !== reqGen) return;
    error.value = formatApiError(err, '加载调用详情失败');
  } finally {
    if (gen === reqGen) {
      loading.value = false;
    }
  }
}

function handleJumpTrace(): void {
  const c = call.value;
  if (!c?.ref_trace_id) return;
  jumpToTrace({
    traceId: c.ref_trace_id,
    env: c.env || undefined,
    windowSince: c.ref_window?.since,
    windowUntil: c.ref_window?.until,
    windowEstimated: c.window_estimated,
    fromAudit: true,
  });
  emit('close');
}

function handleJumpLocate(): void {
  const c = call.value;
  if (!c || (!c.ref_host && !c.ref_repo)) return;
  jumpToLocate({
    env: c.env || undefined,
    host: c.ref_host || undefined,
    repo: c.ref_repo || undefined,
    stack: c.err || undefined,
    fromAudit: true,
  });
  emit('close');
}

watch(
  () => [props.payload.callId, props.payload.call] as const,
  () => {
    void loadCallIfNeeded();
  },
  { immediate: true },
);
</script>

<template>
  <SlideDrawer
    embedded
    :title="`调用详情 · ${payload.callId}`"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <div v-if="loading" class="empty-state">正在加载调用详情…</div>

    <NoticeBanner v-else-if="error" tone="error">
      <span>{{ error }}</span>
    </NoticeBanner>

    <template v-else-if="call">
      <div class="flex">
        <strong class="mono text-lg">{{ call.tool }}</strong>
        <StatusBadge v-if="call.ok && healedMessages.length > 0" tone="info">
          已自愈
        </StatusBadge>
        <StatusBadge v-else-if="call.ok" tone="success">成功</StatusBadge>
        <StatusBadge v-else tone="error">{{ call.cat || '失败' }}</StatusBadge>
      </div>

      <KeyValueGrid :items="kvItems" />

      <div v-if="call.err" class="stack-sm">
        <div class="row">
          <h3>脱敏错误信息</h3>
          <button
            type="button"
            class="btn btn-sm"
            @click="copyText(call.err, '错误信息')"
          >
            <AppIcon name="copy" size="sm" />
            <span>复制</span>
          </button>
        </div>
        <CodeViewer :content="call.err" wrap />
      </div>

      <NoticeBanner v-if="healedMessages.length > 0" tone="info">
        <div class="stack-xs">
          <strong>运行时自愈记录</strong>
          <span v-for="(msg, i) in healedMessages" :key="i" class="mono text-sm">
            {{ msg }}
          </span>
        </div>
      </NoticeBanner>
    </template>

    <template #footer>
      <button
        v-if="call?.ref_trace_id"
        type="button"
        class="btn btn-primary"
        @click="handleJumpTrace"
      >
        追踪业务日志 →
      </button>
      <button
        v-if="call && (call.ref_host || call.ref_repo)"
        type="button"
        class="btn btn-primary"
        @click="handleJumpLocate"
      >
        打开源码定位 →
      </button>
      <button type="button" class="btn" @click="emit('close')">关闭</button>
    </template>
  </SlideDrawer>
</template>
