<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue';
import { formatApiError, getOpLogFile, getOpLogFiles } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import CodeViewer from '@/components/ui/CodeViewer.vue';
import FilterChip from '@/components/ui/FilterChip.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type { OpLogFileInfo, OpLogFileResponse } from '@/types/api';

const AUTO_REFRESH_MS = 3000;

const { selectedOpLog, setSelectedOpLog } = useNav();
const { copyText, showToast } = useToast();
const { formatBytes, formatDateTime, formatNumber } = useFormat();

const files = ref<OpLogFileInfo[]>([]);
const loadingFiles = ref(false);
const loadingLog = ref(false);
const error = ref<string | null>(null);
const logData = ref<OpLogFileResponse | null>(null);

const grepText = ref('');
const lineCount = ref<number>(200);
const autoRefresh = ref(false);

let reqGen = 0;
let autoTimer: ReturnType<typeof setTimeout> | null = null;
let grepTimer: ReturnType<typeof setTimeout> | null = null;

const chipFiles = computed<OpLogFileInfo[]>(() => {
  const list = [...files.value];
  const cur = selectedOpLog.value;
  if (cur && !list.some((f) => f.name === cur)) {
    list.push({ name: cur, exists: false, size: 0, mtime: null });
  }
  return list;
});

const terminalContent = computed(() => {
  if (!logData.value) {
    return loadingLog.value ? '正在读取日志…' : '请选择一个运维日志文件';
  }
  if (!logData.value.exists) {
    return `（日志文件 ${logData.value.file} 尚未生成）`;
  }
  if (logData.value.lines.length === 0) {
    return grepText.value.trim() ? '（无匹配关键词的日志行）' : '（当前日志文件为空）';
  }
  return logData.value.lines.join('\n');
});

function clearAutoTimer(): void {
  if (autoTimer !== null) {
    clearTimeout(autoTimer);
    autoTimer = null;
  }
}

function scheduleAutoRefresh(gen: number): void {
  clearAutoTimer();
  if (!autoRefresh.value) return;
  autoTimer = setTimeout(() => {
    autoTimer = null;
    if (gen !== reqGen || !autoRefresh.value) return;
    void fetchCurrentLog(true);
  }, AUTO_REFRESH_MS);
}

async function fetchFileList(): Promise<void> {
  loadingFiles.value = true;
  try {
    const res = await getOpLogFiles();
    files.value = res.files ?? [];
    if (!selectedOpLog.value && files.value.length > 0) {
      setSelectedOpLog(files.value[0].name);
    }
  } catch (err) {
    error.value = formatApiError(err, '获取运维日志白名单失败');
  } finally {
    loadingFiles.value = false;
  }
}

async function fetchCurrentLog(fromAuto = false): Promise<void> {
  const name = selectedOpLog.value;
  if (!name) return;
  clearAutoTimer();
  const gen = ++reqGen;
  if (!fromAuto) loadingLog.value = true;
  error.value = null;
  try {
    const res = await getOpLogFile({
      name,
      lines: lineCount.value,
      grep: grepText.value.trim() || undefined,
    });
    if (gen !== reqGen) return;
    logData.value = res;
    if (res.error) {
      error.value = res.error;
      if (autoRefresh.value) {
        autoRefresh.value = false;
        showToast('日志读取异常，已自动暂停刷新', { tone: 'error' });
      }
      return;
    }
    scheduleAutoRefresh(gen);
  } catch (err) {
    if (gen !== reqGen) return;
    error.value = formatApiError(err, `读取 ${name} 失败`);
    if (autoRefresh.value) {
      autoRefresh.value = false;
      showToast('自动刷新遇到错误，已暂停', { tone: 'error' });
    }
  } finally {
    if (gen === reqGen) {
      loadingLog.value = false;
    }
  }
}

function selectFile(name: string): void {
  if (selectedOpLog.value === name) {
    void fetchCurrentLog(false);
    return;
  }
  setSelectedOpLog(name);
}

function onGrepInput(): void {
  if (grepTimer !== null) clearTimeout(grepTimer);
  grepTimer = setTimeout(() => {
    grepTimer = null;
    void fetchCurrentLog(false);
  }, 300);
}

function onAutoRefreshChange(): void {
  if (autoRefresh.value) {
    showToast('已开启每 3 秒自动刷新');
    void fetchCurrentLog(false);
  } else {
    clearAutoTimer();
    showToast('已暂停自动刷新');
  }
}

function copyLog(): void {
  const text = logData.value?.lines?.join('\n') ?? '';
  if (!text) {
    showToast('暂无可复制的日志内容', { tone: 'error' });
    return;
  }
  void copyText(text, '日志片段');
}

watch(
  () => selectedOpLog.value,
  (nextName) => {
    if (nextName) {
      void fetchCurrentLog(false);
    }
  },
  { immediate: true },
);

onMounted(() => {
  void fetchFileList();
});

onBeforeUnmount(() => {
  clearAutoTimer();
  if (grepTimer !== null) {
    clearTimeout(grepTimer);
    grepTimer = null;
  }
  reqGen += 1;
});
</script>

<template>
  <section class="panel panel-pad stack">
    <div class="row">
      <div class="flex">
        <FilterChip
          v-for="f in chipFiles"
          :key="f.name"
          :active="selectedOpLog === f.name"
          mono
          @click="selectFile(f.name)"
        >
          <span>{{ f.name }}</span>
          <span v-if="f.exists && f.size > 0" class="chip-meta num">
            {{ formatBytes(f.size, 0) }}
          </span>
        </FilterChip>
        <span v-if="!loadingFiles && chipFiles.length === 0" class="muted text-sm">
          暂无白名单日志文件
        </span>
      </div>

      <div class="flex">
        <input
          v-model="grepText"
          type="text"
          class="w-170"
          placeholder="关键词过滤 (grep)..."
          aria-label="关键词过滤"
          @input="onGrepInput"
          @keyup.enter="fetchCurrentLog(false)"
        />
        <select
          v-model.number="lineCount"
          aria-label="读取末尾行数"
          @change="fetchCurrentLog(false)"
        >
          <option :value="200">末尾 200 行</option>
          <option :value="500">末尾 500 行</option>
          <option :value="1000">末尾 1000 行</option>
        </select>
        <label class="check-label">
          <input
            v-model="autoRefresh"
            type="checkbox"
            @change="onAutoRefreshChange"
          />
          自动刷新 (3s)
        </label>
        <button
          type="button"
          class="btn btn-sm"
          :disabled="loadingLog"
          @click="fetchCurrentLog(false)"
        >
          <AppIcon name="refresh" size="sm" />
          <span>刷新</span>
        </button>
        <button
          type="button"
          class="btn btn-sm"
          @click="copyLog"
        >
          <AppIcon name="copy" size="sm" />
          <span>复制</span>
        </button>
      </div>
    </div>

    <div v-if="logData" class="row text-xs muted">
      <div class="flex">
        <span class="mono font-medium text-fg">{{ logData.file }}</span>
        <span v-if="logData.exists" class="num">
          {{ formatBytes(logData.size) }}
        </span>
        <span v-if="logData.mtime" class="num">
          更新于 {{ formatDateTime(logData.mtime) }}
        </span>
      </div>
      <div class="flex">
        <StatusBadge
          v-if="logData.total_matched !== null && logData.total_matched !== undefined"
          tone="info"
          num
        >
          匹配 {{ formatNumber(logData.total_matched) }} 行
        </StatusBadge>
        <StatusBadge v-if="logData.truncated" tone="warning">
          已截断（仅展示末尾 {{ lineCount }} 行）
        </StatusBadge>
        <StatusBadge v-if="autoRefresh" tone="success" dot pulse>
          自动刷新中
        </StatusBadge>
      </div>
    </div>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
    </NoticeBanner>

    <CodeViewer :content="terminalContent" tall wrap />
  </section>
</template>

<style scoped>
.chip-meta {
  font-size: 10.5px;
  opacity: 0.72;
}
</style>
