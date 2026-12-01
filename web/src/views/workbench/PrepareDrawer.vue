<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import { formatApiError, invokeAdminTool, prepareCode } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type {
  ElkEnvInfo,
  ElkEnvsToolResult,
  PrepareCodeRequest,
  TextToolResult,
} from '@/types/api';
import type { DrawerPayloadMap } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['prepare'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint } = useAuth();
const { dispatchTask } = useTasks();
const { showToast } = useToast();

const repo = ref(props.payload.repo ?? '');
const env = ref(props.payload.env ?? '');
const branch = ref(props.payload.branch ?? '');
const commit = ref(props.payload.commit ?? '');
const buildIndex = ref(true);
const refresh = ref(false);
const prodConfirmed = ref(false);

const environments = ref<ElkEnvInfo[]>([]);
const defaultEnv = ref('');
const repoSuggestions = ref<string[]>([]);
const submitting = ref(false);
const submitError = ref<string | null>(null);

watch(
  () => props.payload,
  (next) => {
    repo.value = next.repo ?? '';
    env.value = next.env ?? '';
    branch.value = next.branch ?? '';
    commit.value = next.commit ?? '';
    buildIndex.value = true;
    refresh.value = false;
    prodConfirmed.value = false;
    submitError.value = null;
  },
);

watch(env, () => {
  prodConfirmed.value = false;
});

const selectedEnvInfo = computed<ElkEnvInfo | null>(
  () => environments.value.find((item) => item.name === env.value) ?? null,
);

const isProdEnv = computed(() => Boolean(selectedEnvInfo.value?.production));
const hasCodePermission = computed(() => Boolean(user.value?.code));
const hasProdPermission = computed(() => Boolean(user.value?.prod));

const commitValidationError = computed<string | null>(() => {
  const c = commit.value.trim();
  if (!c) return null;
  if (!/^[0-9a-fA-F]{7,64}$/.test(c)) {
    return '精确 Commit 须为 7–64 位十六进制哈希';
  }
  return null;
});

const canSubmit = computed(() => {
  if (!writeEnabled.value || !hasCodePermission.value) return false;
  if (!repo.value.trim()) return false;
  if (commitValidationError.value) return false;
  if (isProdEnv.value && (!hasProdPermission.value || !prodConfirmed.value)) {
    return false;
  }
  return true;
});

function envOptionLabel(item: ElkEnvInfo): string {
  const tags: string[] = [];
  if (item.name === defaultEnv.value) tags.push('默认');
  if (item.production) tags.push('生产');
  return tags.length ? `${item.name} (${tags.join(' · ')})` : item.name;
}

function parseRepoNamesFromText(text: string): string[] {
  const names = new Set<string>();
  for (const rawLine of text.split('\n')) {
    const line = rawLine.trim();
    if (!line || line.startsWith('#') || line.startsWith('同步') || line.startsWith('上次') || line.startsWith('下次')) {
      continue;
    }
    const bullet = line.replace(/^[-*•]\s*/, '');
    const token = bullet.split(/\s+/)[0]?.replace(/:$/, '') ?? '';
    if (token && /^[A-Za-z0-9_.-]+(?:\/[A-Za-z0-9_.-]+)?$/.test(token) && !token.includes('://')) {
      const base = token.includes('/') ? token.split('/').pop() || token : token;
      if (base.length >= 2) names.add(base);
    }
  }
  return Array.from(names).sort();
}

onMounted(async () => {
  try {
    const res = await invokeAdminTool<ElkEnvsToolResult>('elk_envs', {});
    environments.value = res.environments ?? [];
    defaultEnv.value = res.default ?? '';
  } catch {
    // Non-blocking: user can still submit with default or manual values
  }

  if (user.value?.code) {
    try {
      const res = await invokeAdminTool<TextToolResult>('code_repos', {});
      repoSuggestions.value = parseRepoNamesFromText(res.text ?? '');
    } catch {
      // Optional autocomplete only
    }
  }
});

async function submitPrepare(): Promise<void> {
  if (!canSubmit.value || submitting.value) return;

  const trimmedRepo = repo.value.trim();
  const trimmedEnv = env.value.trim();
  const trimmedBranch = branch.value.trim();
  const trimmedCommit = commit.value.trim();

  const req: PrepareCodeRequest = {
    repo: trimmedRepo,
    index: buildIndex.value,
  };
  if (trimmedEnv) req.env = trimmedEnv;
  if (trimmedBranch) req.branch = trimmedBranch;
  if (trimmedCommit) req.commit = trimmedCommit;
  if (refresh.value) req.refresh = true;
  if (isProdEnv.value && prodConfirmed.value) req.confirm_production = true;

  const targetRef = trimmedCommit
    ? `${trimmedRepo}@${trimmedCommit.slice(0, 10)}`
    : trimmedBranch
      ? `${trimmedRepo}@${trimmedBranch}`
      : trimmedRepo;

  submitting.value = true;
  submitError.value = null;

  try {
    await dispatchTask(() => prepareCode(req), {
      label: `准备工作树与索引 · ${targetRef}`,
      openDrawer: 'detail',
    });
    props.payload.onSubmitted?.();
  } catch (err) {
    const msg = formatApiError(err, '提交准备工作树任务失败');
    submitError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    submitting.value = false;
  }
}
</script>

<template>
  <SlideDrawer
    embedded
    title="准备工作树与索引"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <p class="muted text-sm">
      为本地已有仓库检出指定分支或精确 Commit 的只读 Worktree，并可选构建 GitNexus 索引。
    </p>

    <NoticeBanner v-if="!writeEnabled" tone="warn">
      {{ writeHint || '当前控制台处于只读模式（未配置允许的写操作 Origin），无法提交准备任务。' }}
    </NoticeBanner>

    <NoticeBanner v-if="!hasCodePermission" tone="warn">
      当前账号缺少源码权限（code），无法执行准备工作树与索引。
    </NoticeBanner>

    <NoticeBanner v-if="submitError" tone="error">
      {{ submitError }}
    </NoticeBanner>

    <div class="field">
      <label class="field-label" for="prepare-repo">仓库名 (repo)</label>
      <input
        id="prepare-repo"
        v-model="repo"
        type="text"
        class="mono"
        list="prepare-repo-suggestions"
        placeholder="如 order-platform"
        autocomplete="off"
      />
      <datalist id="prepare-repo-suggestions">
        <option v-for="item in repoSuggestions" :key="item" :value="item" />
      </datalist>
      <span v-if="repoSuggestions.length > 0" class="field-hint">
        可从已同步仓库中选择，或直接输入本地仓库目录名
      </span>
    </div>

    <div class="field">
      <label class="field-label" for="prepare-env">ELK 环境（可选）</label>
      <select id="prepare-env" v-model="env">
        <option value="">跟随服务端默认环境</option>
        <option v-for="item in environments" :key="item.name" :value="item.name">
          {{ envOptionLabel(item) }}
        </option>
      </select>
      <span class="field-hint">决定默认代码分支及日志部署版本对齐环境</span>
    </div>

    <div class="grid-2">
      <div class="field">
        <label class="field-label" for="prepare-branch">分支（可选）</label>
        <input
          id="prepare-branch"
          v-model="branch"
          type="text"
          class="mono"
          placeholder="留空按环境默认分支"
        />
      </div>
      <div class="field">
        <label class="field-label" for="prepare-commit">精确 Commit（可选）</label>
        <input
          id="prepare-commit"
          v-model="commit"
          type="text"
          class="mono"
          placeholder="留空按分支 HEAD"
        />
      </div>
    </div>

    <NoticeBanner v-if="commitValidationError" tone="error">
      {{ commitValidationError }}
    </NoticeBanner>

    <div class="stack-sm">
      <label class="check-label">
        <input v-model="buildIndex" type="checkbox" />
        <span>同时构建 GitNexus 索引（index）</span>
      </label>
      <label class="check-label">
        <input v-model="refresh" type="checkbox" />
        <span>强制推进到分支 HEAD，忽略近期使用租约保护（refresh）</span>
      </label>
    </div>

    <NoticeBanner v-if="isProdEnv" tone="error">
      <div class="stack-xs">
        <strong>生产环境（{{ env }}）保护提醒</strong>
        <span v-if="!hasProdPermission">
          当前账号未开通生产环境（prod）权限，无法针对生产环境提交准备任务。
        </span>
        <label v-else class="check-label wb-prod-confirm-label">
          <input v-model="prodConfirmed" type="checkbox" />
          <span>我确认本次准备工作树涉及生产环境（confirm_production）</span>
        </label>
      </div>
    </NoticeBanner>

    <template #footer>
      <button type="button" class="btn" :disabled="submitting" @click="emit('close')">
        取消
      </button>
      <button
        type="button"
        class="btn btn-primary"
        :disabled="submitting || !canSubmit"
        @click="submitPrepare"
      >
        {{ submitting ? '提交中...' : '提交准备任务' }}
      </button>
    </template>
  </SlideDrawer>
</template>

<style scoped>
.wb-prod-confirm-label {
  color: var(--error);
  font-weight: 500;
}
</style>
