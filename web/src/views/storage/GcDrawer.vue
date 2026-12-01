<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { ApiError, formatApiError, gcDryRun, gcExecute, getStorage } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useFormat } from '@/composables/useFormat';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { GcPreviewItem, StorageWorktreeItem } from '@/types/api';
import type { DrawerPayloadMap } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['gc'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { writeEnabled, writeHint } = useAuth();
const { confirm } = useConfirm();
const { dispatchTask } = useTasks();
const { showToast } = useToast();
const { formatBytes } = useFormat();

const daysInput = ref<string>(String(props.payload.branchDays ?? 10));
const exactDaysInput = ref<string>(String(props.payload.exactDays ?? 3));

const previewId = ref<string | null>(null);
const expiresIn = ref<number>(0);
const previewItems = ref<GcPreviewItem[]>([]);
const selectedNames = ref<Set<string>>(new Set());
const previewLoading = ref(false);
const previewError = ref<string | null>(null);
const previewStale = ref(false);
const submitting = ref(false);

const storageWorktrees = ref<StorageWorktreeItem[]>([]);

let dryRunGen = 0;
let debounceTimer: ReturnType<typeof setTimeout> | null = null;
let unmounted = false;

const worktreeMap = computed(() => {
  const m = new Map<string, StorageWorktreeItem>();
  for (const w of storageWorktrees.value) {
    m.set(w.name, w);
  }
  return m;
});

const protectedWorktrees = computed(() => {
  const previewNameSet = new Set(previewItems.value.map((i) => i.name));
  return storageWorktrees.value.filter(
    (w) =>
      !previewNameSet.has(w.name) &&
      (w.protected || w.leased || Boolean(w.dirty) || w.state === 'building'),
  );
});

const selectedList = computed(() =>
  previewItems.value.filter((item) => selectedNames.value.has(item.name)),
);

const selectedTotalBytes = computed(() =>
  selectedList.value.reduce((sum, item) => sum + item.bytes, 0),
);

const allSelected = computed(
  () =>
    previewItems.value.length > 0 &&
    selectedList.value.length === previewItems.value.length,
);

const parsedThresholds = computed<{
  valid: boolean;
  days: number;
  exactDays: number;
  error: string | null;
}>(() => {
  const d = Number(daysInput.value.trim());
  const e = Number(exactDaysInput.value.trim());
  if (
    daysInput.value.trim() === '' ||
    exactDaysInput.value.trim() === '' ||
    !Number.isFinite(d) ||
    !Number.isFinite(e) ||
    d < 0 ||
    e < 0
  ) {
    return { valid: false, days: 0, exactDays: 0, error: '闲置阈值必须为非负数字（天）' };
  }
  return { valid: true, days: d, exactDays: e, error: null };
});

const canExecute = computed(
  () =>
    writeEnabled.value &&
    !previewLoading.value &&
    !previewStale.value &&
    Boolean(previewId.value) &&
    selectedList.value.length > 0 &&
    !submitting.value,
);

function clearDebounce(): void {
  if (debounceTimer !== null) {
    clearTimeout(debounceTimer);
    debounceTimer = null;
  }
}

async function runDryRun(): Promise<void> {
  clearDebounce();
  const parsed = parsedThresholds.value;
  if (!parsed.valid) {
    previewId.value = null;
    previewStale.value = true;
    previewError.value = parsed.error;
    return;
  }

  const gen = ++dryRunGen;
  previewLoading.value = true;
  previewError.value = null;
  previewId.value = null;

  try {
    const res = await gcDryRun({
      days: parsed.days,
      exact_days: parsed.exactDays,
    });
    if (unmounted || gen !== dryRunGen) return;
    previewId.value = res.preview_id;
    expiresIn.value = res.expires_in;
    previewItems.value = res.items ?? [];
    selectedNames.value = new Set(previewItems.value.map((i) => i.name));
    previewStale.value = false;
  } catch (err) {
    if (unmounted || gen !== dryRunGen) return;
    previewId.value = null;
    previewStale.value = true;
    previewError.value = formatApiError(err, '获取 GC 预览清单失败');
  } finally {
    if (!unmounted && gen === dryRunGen) {
      previewLoading.value = false;
    }
  }
}

function handleThresholdInput(): void {
  // Strict two-step protocol: immediately invalidate preview_id on any threshold change
  previewId.value = null;
  previewStale.value = true;
  clearDebounce();

  if (!parsedThresholds.value.valid) {
    previewError.value = parsedThresholds.value.error;
    return;
  }
  previewError.value = null;
  debounceTimer = setTimeout(() => {
    if (!unmounted) {
      void runDryRun();
    }
  }, 350);
}

function toggleItem(name: string, checked: boolean): void {
  const next = new Set(selectedNames.value);
  if (checked) next.add(name);
  else next.delete(name);
  selectedNames.value = next;
}

function toggleSelectAll(): void {
  if (allSelected.value) {
    selectedNames.value = new Set();
  } else {
    selectedNames.value = new Set(previewItems.value.map((i) => i.name));
  }
}

function worktreeMetaText(name: string): string {
  const info = worktreeMap.value.get(name);
  if (!info) return '符合当前闲置阈值';
  const kindLabel =
    info.kind === 'residue'
      ? '残留目录'
      : info.kind === 'exact'
        ? '精确提交'
        : '分支副本';
  return `闲置 ${info.idle_days.toFixed(1)} 天 · ${kindLabel}`;
}

function protectedReason(w: StorageWorktreeItem): string {
  if (w.state === 'building') return '索引构建中';
  if (w.leased) return '租约保护中';
  if (w.dirty) return '脏目录';
  return '受保护';
}

async function handleExecute(): Promise<void> {
  if (!canExecute.value || !previewId.value) return;
  const names = selectedList.value.map((i) => i.name);
  const totalText = formatBytes(selectedTotalBytes.value);

  const accepted = await confirm({
    title: `确认清理 ${names.length} 项缓存？`,
    desc: `预计释放 ${totalText} 磁盘空间。服务端将基于当前预览快照逐项加锁复核租约、构建状态与目录身份，再安全删除并记入管理变更审计。`,
    confirmText: '执行清理',
    danger: true,
    note: `预览 ID：${previewId.value.slice(0, 12)}`,
  });
  if (!accepted) return;

  const activePreviewId = previewId.value;
  submitting.value = true;
  try {
    await dispatchTask(
      () =>
        gcExecute({
          preview_id: activePreviewId,
          names,
        }),
      {
        label: `闲置空间 GC 清理（${names.length} 项）`,
        openDrawer: 'detail',
        onCompleted: () => {
          props.payload.onCompleted?.();
        },
      },
    );
  } catch (err) {
    if (err instanceof ApiError && err.status === 409) {
      previewId.value = null;
      previewStale.value = true;
      showToast(`${formatApiError(err, 'GC 预览已失效')}，正在自动重新预览`, {
        tone: 'error',
      });
      void runDryRun();
    } else {
      showToast(formatApiError(err, '执行 GC 清理失败'), { tone: 'error' });
    }
  } finally {
    submitting.value = false;
  }
}

async function loadStorageContext(): Promise<void> {
  try {
    const snap = await getStorage(false);
    if (!unmounted && snap.data?.worktrees) {
      storageWorktrees.value = snap.data.worktrees;
    }
  } catch {
    // Non-critical enrichment for protected items display
  }
}

onMounted(() => {
  void loadStorageContext();
  void runDryRun();
});

onBeforeUnmount(() => {
  unmounted = true;
  dryRunGen += 1;
  clearDebounce();
});
</script>

<template>
  <SlideDrawer
    embedded
    title="清理闲置缓存（GC）"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <p class="muted text-sm">
      严格两阶段清理：修改阈值会立即作废旧预览并重新执行 dry-run，执行前服务端会再次加锁校验目录身份与租约保护。
    </p>

    <NoticeBanner v-if="!writeEnabled" tone="warn">
      {{ writeHint || '当前处于只读模式，仅可预览候选清单，无法执行清理。' }}
    </NoticeBanner>

    <!-- Editable Thresholds -->
    <div class="grid-2">
      <div class="field">
        <label for="gc-days" class="field-label">分支闲置阈值（天）</label>
        <input
          id="gc-days"
          v-model="daysInput"
          type="number"
          min="0"
          step="1"
          class="mono num"
          @input="handleThresholdInput"
        />
      </div>
      <div class="field">
        <label for="gc-exact-days" class="field-label">精确提交闲置阈值（天）</label>
        <input
          id="gc-exact-days"
          v-model="exactDaysInput"
          type="number"
          min="0"
          step="1"
          class="mono num"
          @input="handleThresholdInput"
        />
      </div>
    </div>

    <div class="row">
      <div class="flex gap-1-5">
        <StatusBadge v-if="previewLoading" tone="info" dot pulse>
          正在生成预览...
        </StatusBadge>
        <StatusBadge v-else-if="previewStale || !previewId" tone="warning">
          阈值已变更，待重新预览
        </StatusBadge>
        <StatusBadge v-else tone="success" dot>
          预览有效（{{ Math.round(expiresIn / 60) }} 分钟内）
        </StatusBadge>
      </div>
      <button
        type="button"
        class="btn btn-sm"
        :disabled="previewLoading || !parsedThresholds.valid"
        @click="runDryRun"
      >
        <AppIcon name="refresh" size="sm" />
        <span>重新预览</span>
      </button>
    </div>

    <NoticeBanner v-if="previewError" tone="error">
      {{ previewError }}
    </NoticeBanner>

    <!-- Candidate List -->
    <div class="stack-sm">
      <div class="row">
        <div class="flex gap-2">
          <h3>可安全清理候选（{{ selectedList.length }} / {{ previewItems.length }}）</h3>
          <button
            v-if="previewItems.length > 0"
            type="button"
            class="btn-link"
            @click="toggleSelectAll"
          >
            {{ allSelected ? '取消全选' : '全选' }}
          </button>
        </div>
        <strong class="mono num text-base">预计释放 {{ formatBytes(selectedTotalBytes) }}</strong>
      </div>

      <div class="panel">
        <div v-if="previewLoading && previewItems.length === 0" class="empty-state">
          正在扫描满足闲置阈值的缓存工作树...
        </div>
        <div v-else-if="previewItems.length === 0" class="empty-state">
          当前阈值下没有可清理的闲置工作树
        </div>
        <template v-else>
          <label
            v-for="item in previewItems"
            :key="item.name"
            class="panel-list-item clickable cursor-pointer"
          >
            <div class="flex gap-2-5 flex-1 min-w-0">
              <input
                type="checkbox"
                :checked="selectedNames.has(item.name)"
                :disabled="previewLoading || previewStale"
                @change="toggleItem(item.name, ($event.target as HTMLInputElement).checked)"
              />
              <div class="stack-xs flex-1 min-w-0">
                <span class="mono font-medium truncate">{{ item.name }}</span>
                <span class="muted text-xs">{{ worktreeMetaText(item.name) }}</span>
              </div>
            </div>
            <span class="mono num font-semibold shrink-0">{{ formatBytes(item.bytes) }}</span>
          </label>
        </template>
      </div>
    </div>

    <!-- Protected / Auto-skipped Worktrees -->
    <div v-if="protectedWorktrees.length > 0" class="stack-sm">
      <h3>已自动跳过（受保护 · {{ protectedWorktrees.length }}）</h3>
      <div class="panel">
        <div
          v-for="w in protectedWorktrees"
          :key="w.name"
          class="panel-list-item opacity-70"
        >
          <span class="mono text-sm truncate">{{ w.name }}</span>
          <StatusBadge tone="default" class="shrink-0">
            {{ protectedReason(w) }}
          </StatusBadge>
        </div>
      </div>
    </div>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button
        type="button"
        class="btn btn-danger"
        :disabled="!canExecute"
        @click="handleExecute"
      >
        {{
          submitting
            ? '派发中...'
            : `确认清理 (${formatBytes(selectedTotalBytes)})`
        }}
      </button>
    </template>
  </SlideDrawer>
</template>
