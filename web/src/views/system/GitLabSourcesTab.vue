<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { adminFetch, formatApiError } from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useDrawer } from '@/composables/useDrawer';
import { useTasks } from '@/composables/useTasks';
import { useToast } from '@/composables/useToast';
import type { AdminTask, GitLabSourceItem } from '@/types/api';

const items = ref<GitLabSourceItem[]>([]);
const environment = ref('');
const busy = ref(false);
const message = ref('');
const error = ref('');

const { user, writeEnabled, writeHint } = useAuth();
const writable = computed(() => writeEnabled.value && Boolean(user.value?.code));
const { confirm } = useConfirm();
const { openGitLabSourceDrawer } = useDrawer();
const { dispatchTask } = useTasks();
const { showToast } = useToast();

async function load(): Promise<void> {
  const data = await adminFetch<{ items: GitLabSourceItem[]; environment: string }>('/gitlab/sources');
  items.value = data.items ?? [];
  environment.value = data.environment ?? '';
}

async function refresh(): Promise<void> {
  error.value = '';
  try {
    await load();
  } catch (e) {
    error.value = formatApiError(e);
  }
}

function openSourceForm(source?: GitLabSourceItem): void {
  openGitLabSourceDrawer(source ?? null, (msg) => {
    message.value = msg;
    void refresh();
  });
}

async function remove(source: GitLabSourceItem): Promise<void> {
  if (
    !(await confirm({
      title: `移除 ${source.name}？`,
      desc: '将删除此来源的凭据并停止后续同步。已下载的仓库会保留。',
      confirmText: '移除',
      danger: true,
    }))
  ) {
    return;
  }
  busy.value = true;
  error.value = '';
  try {
    await adminFetch('/gitlab/sources', { method: 'DELETE', body: { id: source.id } });
    await load();
    message.value = '来源已移除。';
    showToast('来源已移除');
  } catch (e) {
    error.value = formatApiError(e);
  } finally {
    busy.value = false;
  }
}

async function sync(source: GitLabSourceItem): Promise<void> {
  busy.value = true;
  error.value = '';
  try {
    await dispatchTask(
      () => adminFetch<AdminTask>('/repos/sync', { method: 'POST', body: { source_id: source.id } }),
      { label: source.name, openDrawer: 'detail', onCompleted: refresh },
    );
    await refresh();
  } catch (e) {
    error.value = formatApiError(e);
  } finally {
    busy.value = false;
  }
}

onMounted(refresh);
</script>

<template>
  <div class="stack">
    <NoticeBanner v-if="!writable" tone="warn">
      <span>{{ writeHint || '配置来源需要源码权限及可写的管理台地址。' }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="environment" tone="info">
      <span>环境变量来源 · <span class="mono">{{ environment }}</span></span>
    </NoticeBanner>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="message" tone="success">
      <span>{{ message }}</span>
    </NoticeBanner>

    <section class="panel">
      <div class="panel-head">
        <h2>GitLab 仓库来源</h2>
        <button
          type="button"
          class="btn btn-primary btn-sm"
          :disabled="!writable || busy"
          @click="openSourceForm()"
        >
          <AppIcon name="plus" size="sm" />
          <span>新增来源</span>
        </button>
      </div>

      <div v-if="!items.length" class="empty-state">
        {{
          environment
            ? '当前仅通过环境变量配置了 GitLab 来源，也可点击右上角「新增来源」添加更多实例。'
            : '添加 GitLab 实例，可按组自动发现并同步仓库。'
        }}
      </div>

      <div v-else>
        <div
          v-for="item in items"
          :key="item.id"
          class="panel-list-item clickable"
          @click="writable && !busy && openSourceForm(item)"
        >
          <div class="stack-xs flex-1 min-w-0">
            <div class="flex gap-2">
              <strong>{{ item.name }}</strong>
              <StatusBadge tone="success" dot>Token 已配置</StatusBadge>
              <StatusBadge v-if="item.state" tone="default">{{ item.state }}</StatusBadge>
            </div>
            <div class="mono text-sm truncate">{{ item.url }}</div>
            <div class="muted text-xs">
              {{ item.groups || '全部成员项目' }}
              <template v-if="item.finished"> · 上次同步 {{ item.finished }}</template>
            </div>
          </div>
          <div class="flex gap-2 shrink-0" @click.stop>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="!writable || busy"
              @click="openSourceForm(item)"
            >
              编辑
            </button>
            <button
              type="button"
              class="btn btn-sm"
              :disabled="!writable || busy"
              @click="sync(item)"
            >
              立即同步
            </button>
            <button
              type="button"
              class="btn btn-sm btn-ghost text-error"
              :disabled="!writable || busy"
              @click="remove(item)"
            >
              移除
            </button>
          </div>
        </div>
      </div>
    </section>
  </div>
</template>
