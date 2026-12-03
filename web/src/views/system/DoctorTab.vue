<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { formatApiError, runDoctor } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import KpiCard from '@/components/ui/KpiCard.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StackedBar from '@/components/ui/StackedBar.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { AdminTask, DoctorResult, DoctorRow } from '@/types/api';
import type { ChartTone, StatusTone } from '@/types/ui';

interface DoctorSection {
  title: string;
  rows: DoctorRow[];
  failCount: number;
  warnCount: number;
  fixedCount: number;
  coverage: { covered: number; total: number; pct: number } | null;
}

const { user, writeEnabled } = useAuth();
const { confirm } = useConfirm();
const { openTaskDetailDrawer } = useDrawer();
const { consumePendingDoctorRun, shellMeta, updateShellMeta } = useNav();
const { tasks, dispatchTask, fetchTasks } = useTasks();
const { copyText, showToast } = useToast();
const { formatDateTime, formatDurationMs } = useFormat();

const connectivity = ref(true);
const confirmProduction = ref(false);
const days = ref<1 | 7 | 30>(7);
const onlyIssues = ref(false);

interface DoctorTaskSnapshot {
  readonly id: string;
  readonly status: AdminTask['status'];
  readonly created: number;
  readonly result: unknown;
  readonly error: string | null;
}

const running = ref(false);
const activeTaskId = ref<string | null>(null);
const lastTask = ref<DoctorTaskSnapshot | null>(null);
const error = ref<string | null>(null);

const doctorResult = computed<DoctorResult | null>(() => {
  const raw = lastTask.value?.result;
  if (!raw || typeof raw !== 'object') return null;
  const obj = raw as Partial<DoctorResult>;
  if (!Array.isArray(obj.rows)) return null;
  return {
    title: typeof obj.title === 'string' ? obj.title : '系统诊断',
    elapsed_ms: typeof obj.elapsed_ms === 'number' ? obj.elapsed_ms : 0,
    rows: obj.rows,
  };
});

function parseCoverageFromRows(rows: DoctorRow[]): { covered: number; total: number; pct: number } | null {
  for (const row of rows) {
    const m = row.message.match(/(\d+)\s*\/\s*(\d+)/);
    if (m) {
      const covered = Number.parseInt(m[1], 10);
      const total = Number.parseInt(m[2], 10);
      if (total > 0 && covered <= total) {
        return {
          covered,
          total,
          pct: Math.round((covered / total) * 100),
        };
      }
    }
  }
  return null;
}

const sections = computed<DoctorSection[]>(() => {
  const rows = doctorResult.value?.rows ?? [];
  if (rows.length === 0) return [];

  const groups: DoctorSection[] = [];
  let current: DoctorSection | null = null;

  for (const row of rows) {
    if (row.level === 'SEC') {
      current = {
        title: row.message,
        rows: [],
        failCount: 0,
        warnCount: 0,
        fixedCount: 0,
        coverage: null,
      };
      groups.push(current);
      continue;
    }
    if (!current) {
      current = {
        title: '诊断摘要',
        rows: [],
        failCount: 0,
        warnCount: 0,
        fixedCount: 0,
        coverage: null,
      };
      groups.push(current);
    }
    current.rows.push(row);
    if (row.level === 'FAIL') current.failCount += 1;
    else if (row.level === 'WARN') current.warnCount += 1;
    else if (row.level === 'FIXED') current.fixedCount += 1;
  }

  for (const sec of groups) {
    if (sec.title.includes('映射') || sec.title.includes('覆盖')) {
      sec.coverage = parseCoverageFromRows(sec.rows);
    }
  }

  return groups;
});

const counts = computed(() => {
  const rows = doctorResult.value?.rows ?? [];
  let fail = 0;
  let warn = 0;
  let fixed = 0;
  let ok = 0;
  for (const r of rows) {
    if (r.level === 'FAIL') fail += 1;
    else if (r.level === 'WARN') warn += 1;
    else if (r.level === 'FIXED') fixed += 1;
    else if (r.level === 'OK') ok += 1;
  }
  return { fail, warn, fixed, ok };
});

const issueSectionsCount = computed(
  () => sections.value.filter((s) => s.failCount > 0 || s.warnCount > 0).length,
);

const displayedSections = computed<DoctorSection[]>(() => {
  const sorted = [...sections.value].sort((a, b) => {
    const aScore = a.failCount * 100 + a.warnCount;
    const bScore = b.failCount * 100 + b.warnCount;
    return bScore - aScore;
  });
  if (!onlyIssues.value) return sorted;
  return sorted.filter((s) => s.failCount > 0 || s.warnCount > 0);
});

function rowBadgeTone(level: string): StatusTone {
  if (level === 'OK') return 'success';
  if (level === 'WARN') return 'warning';
  if (level === 'FAIL') return 'error';
  if (level === 'FIXED') return 'info';
  return 'default';
}

function sectionBadge(sec: DoctorSection): { label: string; tone: StatusTone } {
  if (sec.failCount > 0) return { label: `FAIL ${sec.failCount}`, tone: 'error' };
  if (sec.warnCount > 0) return { label: `WARN ${sec.warnCount}`, tone: 'warning' };
  if (sec.fixedCount > 0) return { label: `FIXED ${sec.fixedCount}`, tone: 'info' };
  if (sec.coverage) {
    return {
      label: `${sec.coverage.pct}% (${sec.coverage.covered}/${sec.coverage.total})`,
      tone: sec.coverage.pct >= 80 ? 'success' : 'warning',
    };
  }
  return { label: 'OK', tone: 'success' };
}

function coverageTone(pct: number): ChartTone {
  if (pct >= 80) return 'success';
  if (pct >= 50) return 'warning';
  return 'error';
}

function applyCompletedTask(task: DoctorTaskSnapshot): void {
  lastTask.value = task;
  activeTaskId.value = null;
  running.value = false;
  if (task.status === 'failed') {
    error.value = task.error || '系统诊断任务执行失败';
    showToast(error.value, { tone: 'error' });
    return;
  }
  error.value = null;
  const res = task.result as Partial<DoctorResult> | null;
  if (res && Array.isArray(res.rows)) {
    const warnOrFail = res.rows.filter(
      (r) => r.level === 'FAIL' || r.level === 'WARN',
    ).length;
    updateShellMeta({ doctorWarnCount: warnOrFail });
  }
  showToast('系统诊断已完成');
}

async function startDoctor(fix: boolean): Promise<void> {
  if (!writeEnabled.value) {
    showToast('当前为只读模式，无法发起诊断任务', { tone: 'error' });
    return;
  }
  if (confirmProduction.value && !user.value?.prod) {
    showToast('当前账号无 prod 权限，已取消包含生产环境', { tone: 'error' });
    confirmProduction.value = false;
    return;
  }

  running.value = true;
  error.value = null;
  try {
    const task = await dispatchTask(
      () =>
        runDoctor({
          connectivity: connectivity.value,
          fix,
          confirm_production: confirmProduction.value,
          days: days.value,
        }),
      {
        label: fix ? '系统诊断与安全修复' : '系统诊断',
        openDrawer: false,
        onCompleted: (doneTask) => {
          applyCompletedTask(doneTask);
        },
      },
    );
    activeTaskId.value = task.id;
    if (task.status === 'success' || task.status === 'failed') {
      applyCompletedTask(task);
    }
  } catch (err) {
    running.value = false;
    activeTaskId.value = null;
    error.value = formatApiError(err, '派发系统诊断任务失败');
    showToast(error.value, { tone: 'error' });
  }
}

async function handleFixClick(): Promise<void> {
  const ok = await confirm({
    title: '执行安全修复（fix=true）',
    desc: '仅修复缓存与运行时状态（清理 .stale 残留、还原只读脏 worktree、清理孤儿文件与悬空索引），绝不改动配置文件或源代码仓库。',
    confirmText: '执行安全修复',
  });
  if (!ok) return;
  await startDoctor(true);
}

function hydrateLatestDoctorTask(): void {
  const found = tasks.value.find((t) => t.kind === 'doctor');
  if (!found) return;
  if (found.status === 'queued' || found.status === 'running') {
    activeTaskId.value = found.id;
    running.value = true;
  } else {
    lastTask.value = found;
    const res = found.result as Partial<DoctorResult> | null;
    if (res && Array.isArray(res.rows)) {
      const warnOrFail = res.rows.filter(
        (r) => r.level === 'FAIL' || r.level === 'WARN',
      ).length;
      updateShellMeta({ doctorWarnCount: warnOrFail });
    }
  }
}

watch(
  () => tasks.value,
  (list) => {
    if (!activeTaskId.value) return;
    const match = list.find((t) => t.id === activeTaskId.value);
    if (match && (match.status === 'success' || match.status === 'failed')) {
      applyCompletedTask(match);
    }
  },
);

watch(
  () => shellMeta.pendingDoctorRun,
  (pending) => {
    if (pending && consumePendingDoctorRun()) {
      void startDoctor(false);
    }
  },
);

onMounted(async () => {
  if (consumePendingDoctorRun()) {
    void startDoctor(false);
    return;
  }
  if (tasks.value.length === 0) {
    try {
      await fetchTasks(true);
    } catch {
      // ignore initial task fetch failure
    }
  }
  hydrateLatestDoctorTask();
});
</script>

<template>
  <div class="stack">
    <section class="panel panel-pad row">
      <div class="flex gap-4">
        <label class="check-label">
          <input v-model="connectivity" type="checkbox" :disabled="running" />
          检查 ELK 连通性与映射
        </label>
        <label
          class="check-label"
          :class="{ 'opacity-70': !user?.prod }"
          :title="!user?.prod ? '当前账号无 prod 权限' : '包含生产环境连通性检查'"
        >
          <input
            v-model="confirmProduction"
            type="checkbox"
            :disabled="running || !user?.prod"
          />
          包含生产环境
        </label>
        <select
          v-model.number="days"
          aria-label="日志分析天数"
          :disabled="running"
        >
          <option :value="1">近 1 天日志</option>
          <option :value="7">近 7 天日志</option>
          <option :value="30">近 30 天日志</option>
        </select>
        <label v-if="issueSectionsCount > 0" class="check-label">
          <input v-model="onlyIssues" type="checkbox" :disabled="running" />
          <span>仅看异常板块 ({{ issueSectionsCount }})</span>
        </label>
      </div>

      <div class="flex">
        <button
          type="button"
          class="btn"
          :disabled="running || !writeEnabled"
          @click="startDoctor(false)"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ running ? '诊断执行中…' : '重新诊断' }}</span>
        </button>
        <button
          type="button"
          class="btn btn-primary"
          :disabled="running || !writeEnabled"
          @click="handleFixClick"
        >
          一键安全修复
        </button>
      </div>
    </section>

    <NoticeBanner v-if="running && activeTaskId" tone="info">
      <span>正在后台运行系统诊断任务（<span class="mono">{{ activeTaskId }}</span>），完成后自动刷新报告…</span>
      <template #actions>
        <button
          type="button"
          class="btn btn-sm"
          @click="openTaskDetailDrawer(activeTaskId)"
        >
          查看任务详情
        </button>
      </template>
    </NoticeBanner>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template v-if="lastTask" #actions>
        <button
          type="button"
          class="btn btn-sm"
          @click="openTaskDetailDrawer(lastTask.id)"
        >
          查看失败详情
        </button>
      </template>
    </NoticeBanner>

    <div class="grid-4">
      <KpiCard
        label="FAIL"
        :value="doctorResult ? counts.fail : '—'"
        :value-tone="doctorResult ? (counts.fail > 0 ? 'error' : 'success') : 'default'"
        :sub="doctorResult ? (counts.fail === 0 ? '无严重阻断项' : '需尽快人工处理') : '点击重新诊断开始体检'"
      />
      <KpiCard
        label="WARN 待处理"
        :value="doctorResult ? counts.warn : '—'"
        :value-tone="doctorResult ? (counts.warn > 0 ? 'warning' : 'success') : 'default'"
        :sub="doctorResult ? `OK 通过 ${counts.ok} 项` : '等待诊断报告'"
      />
      <KpiCard
        label="FIXED 已修复"
        :value="doctorResult ? counts.fixed : '—'"
        :value-tone="doctorResult && counts.fixed > 0 ? 'info' : 'default'"
        sub="缓存与运行时自动自愈项"
      />
      <KpiCard
        label="上次耗时"
        :value="doctorResult ? formatDurationMs(doctorResult.elapsed_ms) : '—'"
        :sub="lastTask ? `运行于 ${formatDateTime(lastTask.created)}` : '尚未执行诊断'"
      />
    </div>

    <div v-if="!doctorResult && !running" class="panel empty-state">
      <span class="empty-icon" aria-hidden="true">
        <AppIcon name="members" size="md" />
      </span>
      <span>
        暂无诊断报告。点击上方 <strong>重新诊断</strong> 运行全链路系统体检（涵盖配置、ELK 连通性、依赖工具、映射覆盖率、Worktree 索引及日志健康）。
      </span>
    </div>

    <div v-else-if="displayedSections.length > 0" class="grid-2">
      <section
        v-for="(sec, idx) in displayedSections"
        :key="sec.title || idx"
        class="panel panel-pad stack-sm"
        :class="{
          'panel-alert-error': sec.failCount > 0,
          'panel-alert-warning': sec.failCount === 0 && sec.warnCount > 0,
        }"
      >
        <div class="row">
          <h2>{{ sec.title }}</h2>
          <StatusBadge :tone="sectionBadge(sec).tone" num>
            {{ sectionBadge(sec).label }}
          </StatusBadge>
        </div>

        <StackedBar
          v-if="sec.coverage"
          size="sm"
          :segments="[
            {
              key: 'covered',
              label: `已映射 ${sec.coverage.covered}/${sec.coverage.total}`,
              value: sec.coverage.covered,
              tone: coverageTone(sec.coverage.pct),
            },
          ]"
          :total="sec.coverage.total"
          aria-label="服务映射覆盖率"
        />

        <div class="stack-sm">
          <div
            v-for="(row, rIdx) in sec.rows"
            :key="rIdx"
            class="doctor-row"
          >
            <div class="doctor-row-main">
              <StatusBadge :tone="rowBadgeTone(row.level)" mono>
                {{ row.level }}
              </StatusBadge>
              <span class="text-base text-secondary doctor-msg">{{ row.message }}</span>
            </div>
            <div v-if="row.action" class="doctor-action row">
              <span class="mono text-xs muted flex-1 min-w-0 doctor-action-text">
                建议：{{ row.action }}
              </span>
              <button
                type="button"
                class="btn-link shrink-0"
                @click="copyText(row.action, '修复建议')"
              >
                <AppIcon name="copy" size="sm" />
                <span>复制</span>
              </button>
            </div>
          </div>
        </div>
      </section>
    </div>
  </div>
</template>

<style scoped>
.doctor-row {
  display: flex;
  flex-direction: column;
  gap: 5px;
  padding-top: 6px;
  border-top: 1px solid var(--border);
}

.doctor-row:first-child {
  padding-top: 0;
  border-top: none;
}

.doctor-row-main {
  display: flex;
  align-items: flex-start;
  gap: 8px;
}

.doctor-msg {
  word-break: break-word;
  line-height: 1.5;
}

.doctor-action {
  padding: 6px 8px;
  border-radius: var(--radius-sm);
  background: var(--surface-subtle);
  border: 1px solid var(--border);
}

.doctor-action-text {
  word-break: break-all;
}
</style>
