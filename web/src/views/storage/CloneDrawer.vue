<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, ref } from 'vue';
import { cloneRepo, formatApiError, invokeAdminTool } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { CloneRepoRequest, ElkEnvInfo, ElkEnvsToolResult } from '@/types/api';
import type { DrawerPayloadMap } from '@/types/ui';

const COMMIT_RE = /^[0-9a-fA-F]{7,64}$/;

const props = defineProps<{
  payload: DrawerPayloadMap['clone'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint } = useAuth();
const { dispatchTask } = useTasks();
const { showToast } = useToast();

const gitUrl = ref('');
const accessToken = ref('');
const branch = ref('');
const commit = ref('');
const selectedEnv = ref('');
const buildIndex = ref(true);
const forceRefresh = ref(false);
const confirmProduction = ref(false);

const envs = ref<ElkEnvInfo[]>([]);
const defaultEnv = ref('');
const envsLoading = ref(false);
const submitting = ref(false);
const formError = ref<string | null>(null);

let unmounted = false;

const canMutateCode = computed(() => writeEnabled.value && Boolean(user.value?.code));

const selectedEnvInfo = computed<ElkEnvInfo | null>(() => {
  const target = selectedEnv.value || defaultEnv.value;
  if (!target) return null;
  return envs.value.find((e) => e.name === target) ?? null;
});

const isProdSelected = computed(() => Boolean(selectedEnvInfo.value?.production));

const lacksProdPerm = computed(() => isProdSelected.value && !user.value?.prod);

const submitDisabled = computed(() => {
  if (!canMutateCode.value || submitting.value) return true;
  if (!gitUrl.value.trim() || !accessToken.value.trim()) return true;
  if (lacksProdPerm.value) return true;
  if (isProdSelected.value && !confirmProduction.value) return true;
  return false;
});

async function loadEnvs(): Promise<void> {
  envsLoading.value = true;
  try {
    const res = await invokeAdminTool<ElkEnvsToolResult>('elk_envs', {});
    if (unmounted) return;
    envs.value = res.environments ?? [];
    defaultEnv.value = res.default ?? '';
  } catch {
    // Env list is optional; backend uses default env when omitted
  } finally {
    if (!unmounted) {
      envsLoading.value = false;
    }
  }
}

function handleEnvChange(): void {
  confirmProduction.value = false;
  formError.value = null;
}

async function handleSubmit(): Promise<void> {
  formError.value = null;
  if (!canMutateCode.value) {
    formError.value = !writeEnabled.value
      ? writeHint.value || '当前处于只读模式，无法执行 Clone'
      : '当前账号缺少查源码（code）权限';
    return;
  }

  const cleanUrl = gitUrl.value.trim();
  const cleanToken = accessToken.value.trim();
  const cleanBranch = branch.value.trim();
  const cleanCommit = commit.value.trim();
  const cleanEnv = selectedEnv.value.trim();

  if (!cleanUrl) {
    formError.value = '请填写 GitLab 仓库地址（需匹配已配置的 ELK_GITLAB_URL 域名）';
    return;
  }
  if (!cleanToken) {
    formError.value = '请填写临时 access_token（read_repository 权限）';
    return;
  }
  if (cleanCommit && !COMMIT_RE.test(cleanCommit)) {
    formError.value = 'Commit 必须为 7–64 位十六进制提交哈希';
    return;
  }
  if (isProdSelected.value) {
    if (!user.value?.prod) {
      formError.value = '当前账号缺少生产环境（prod）权限，无法针对生产环境执行该任务';
      return;
    }
    if (!confirmProduction.value) {
      formError.value = '已选择生产环境，请勾选二次确认后提交';
      return;
    }
  }

  const req: CloneRepoRequest = {
    git_url: cleanUrl,
    access_token: cleanToken,
    index: buildIndex.value,
    refresh: forceRefresh.value,
  };
  if (cleanBranch) req.branch = cleanBranch;
  if (cleanCommit) req.commit = cleanCommit;
  if (cleanEnv) {
    req.env = cleanEnv;
  } else if (isProdSelected.value && selectedEnvInfo.value?.name) {
    req.env = selectedEnvInfo.value.name;
  }
  if (isProdSelected.value && confirmProduction.value) {
    req.confirm_production = true;
  }

  submitting.value = true;
  try {
    await dispatchTask(() => cloneRepo(req), {
      label: '手动 Clone 仓库',
      openDrawer: 'detail',
      onCompleted: () => {
        props.payload.onSubmitted?.();
      },
    });
    // Wipe ephemeral token from reactive state immediately after dispatch
    accessToken.value = '';
    props.payload.onSubmitted?.();
  } catch (err) {
    const msg = formatApiError(err, '提交手动 Clone 任务失败');
    formError.value = msg;
    showToast(msg, { tone: 'error' });
  } finally {
    submitting.value = false;
  }
}

onMounted(() => {
  void loadEnvs();
});

onBeforeUnmount(() => {
  unmounted = true;
  accessToken.value = '';
});
</script>

<template>
  <SlideDrawer
    embedded
    title="管理员手动 Clone 仓库"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner tone="info">
      临时 access_token 仅通过内存传递给后台子进程，绝不写入 remote URL、配置文件、审计记录或磁盘日志。
    </NoticeBanner>

    <NoticeBanner v-if="!canMutateCode" tone="warn">
      {{
        !writeEnabled
          ? writeHint || '当前处于只读模式，无法提交 Clone 任务。'
          : '当前账号缺少查源码（code）权限，无法提交 Clone 任务。'
      }}
    </NoticeBanner>

    <NoticeBanner v-if="formError" tone="error">
      {{ formError }}
    </NoticeBanner>

    <form id="clone-repo-form" class="stack" @submit.prevent="handleSubmit">
      <div class="field">
        <label for="clone-git-url" class="field-label">GitLab 仓库地址（必填）</label>
        <input
          id="clone-git-url"
          v-model="gitUrl"
          type="text"
          class="mono"
          placeholder="https://gitlab.example.com/group/repo.git"
          autocomplete="off"
          required
        />
        <span class="field-hint">须与服务端 ELK_GITLAB_URL 同源，且不得包含内嵌凭据或查询参数</span>
      </div>

      <div class="field">
        <label for="clone-access-token" class="field-label">
          临时 access_token（read_repository，必填）
        </label>
        <input
          id="clone-access-token"
          v-model="accessToken"
          type="password"
          class="mono"
          placeholder="glpat-..."
          autocomplete="new-password"
          required
        />
      </div>

      <div class="grid-2">
        <div class="field">
          <label for="clone-branch" class="field-label">目标分支（可选）</label>
          <input
            id="clone-branch"
            v-model="branch"
            type="text"
            class="mono"
            placeholder="留空按环境默认分支"
          />
        </div>
        <div class="field">
          <label for="clone-commit" class="field-label">精确 Commit（可选）</label>
          <input
            id="clone-commit"
            v-model="commit"
            type="text"
            class="mono"
            placeholder="7–64 位提交哈希"
          />
        </div>
      </div>

      <div class="field">
        <label for="clone-env" class="field-label">关联 ELK 环境（可选）</label>
        <select
          id="clone-env"
          v-model="selectedEnv"
          :disabled="envsLoading"
          @change="handleEnvChange"
        >
          <option value="">
            默认环境{{ defaultEnv ? ` (${defaultEnv})` : '' }}
          </option>
          <option v-for="env in envs" :key="env.name" :value="env.name">
            {{ env.name }}{{ env.production ? ' [PROD]' : '' }}
          </option>
        </select>
        <span class="field-hint">用于决定未指定分支时的默认部署分支映射</span>
      </div>

      <NoticeBanner v-if="isProdSelected" tone="error">
        <div class="stack-sm">
          <span>
            <strong>已选择生产环境（{{ selectedEnvInfo?.name }}）</strong>
            <template v-if="lacksProdPerm"> · 当前账号缺少 prod 权限，无法提交</template>
            <template v-else> · 提交前须完成生产二次确认</template>
          </span>
          <label v-if="!lacksProdPerm" class="check-label">
            <input v-model="confirmProduction" type="checkbox" />
            <span>我确认本次 Clone 任务关联生产环境</span>
          </label>
        </div>
      </NoticeBanner>

      <div class="stack-sm pt-2 border-t">
        <label class="check-label">
          <input v-model="buildIndex" type="checkbox" />
          <span>Clone 完成后自动准备 Worktree 与 GitNexus 索引</span>
        </label>
        <label class="check-label">
          <input v-model="forceRefresh" type="checkbox" />
          <span>若本地已存在该分支工作树，强制刷新到远端最新</span>
        </label>
      </div>
    </form>

    <template #footer>
      <button type="button" class="btn" @click="emit('close')">取消</button>
      <button
        type="submit"
        form="clone-repo-form"
        class="btn btn-primary"
        :disabled="submitDisabled"
      >
        {{ submitting ? '提交中...' : '提交后台 Clone 任务' }}
      </button>
    </template>
  </SlideDrawer>
</template>
