<script setup lang="ts">
import { computed, ref, watch } from 'vue';
import { adminFetch, formatApiError } from '@/api/client';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import { useAuth } from '@/composables/useAuth';
import { useToast } from '@/composables/useToast';
import type { DrawerPayloadMap } from '@/types/ui';

const props = defineProps<{
  payload: DrawerPayloadMap['gitlab-source'];
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint } = useAuth();
const { showToast } = useToast();

const id = ref('');
const name = ref('');
const url = ref('');
const groups = ref('');
const token = ref('');

const busy = ref(false);
const errorMessage = ref('');
const testSuccess = ref('');
const preview = ref<string[]>([]);

const isEdit = computed(() => Boolean(id.value));
const writable = computed(() => writeEnabled.value && Boolean(user.value?.code));

function resetFromPayload(): void {
  const src = props.payload.source;
  id.value = src?.id ?? '';
  name.value = src?.name ?? '';
  url.value = src?.url ?? '';
  groups.value = src?.groups ?? '';
  token.value = '';
  errorMessage.value = '';
  testSuccess.value = '';
  preview.value = [];
}

watch(
  () => props.payload.source,
  () => {
    resetFromPayload();
  },
  { immediate: true },
);

function clearTestState(): void {
  errorMessage.value = '';
  testSuccess.value = '';
  preview.value = [];
}

async function submit(testOnly: boolean): Promise<void> {
  if (!writable.value) {
    errorMessage.value = writeHint.value || '配置来源需要源码权限及可写的管理台地址。';
    return;
  }
  const body = {
    id: id.value,
    name: name.value.trim(),
    url: url.value.trim(),
    groups: groups.value.trim(),
    token: token.value,
  };
  if (!body.name || !body.url) {
    errorMessage.value = '请填写来源名称与 GitLab 实例地址。';
    return;
  }
  if (!isEdit.value && !body.token) {
    errorMessage.value = '新增来源必须填写访问令牌。';
    return;
  }

  busy.value = true;
  errorMessage.value = '';
  testSuccess.value = '';
  preview.value = [];
  try {
    if (testOnly) {
      const res = await adminFetch<{ total: number; projects: string[] }>('/gitlab/sources/test', {
        method: 'POST',
        body,
      });
      testSuccess.value = `连接成功，可同步 ${res.total} 个项目`;
      preview.value = res.projects ?? [];
    } else {
      await adminFetch('/gitlab/sources', { method: 'POST', body });
      const msg = '来源已保存，下次同步即生效。';
      showToast(msg);
      props.payload.onSaved?.(msg);
      emit('close');
    }
  } catch (e) {
    errorMessage.value = formatApiError(e);
  } finally {
    busy.value = false;
  }
}
</script>

<template>
  <SlideDrawer
    embedded
    :title="isEdit ? `编辑 GitLab 来源 · ${name || payload.source?.name}` : '新增 GitLab 仓库来源'"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="!writable" tone="warn">
      <span>{{ writeHint || '配置来源需要源码权限及可写的管理台地址。' }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="errorMessage" tone="error">
      <span>{{ errorMessage }}</span>
    </NoticeBanner>

    <NoticeBanner v-if="testSuccess" tone="success">
      <span>{{ testSuccess }}</span>
    </NoticeBanner>

    <form
      id="gitlab-source-form"
      class="stack"
      @submit.prevent="submit(false)"
      @input="clearTestState"
    >
      <div class="field">
        <label class="field-label" for="gitlab-source-name">来源名称</label>
        <input
          id="gitlab-source-name"
          v-model="name"
          type="text"
          required
          maxlength="80"
          placeholder="例如：研发平台"
          :disabled="busy"
        />
      </div>

      <div class="field">
        <label class="field-label" for="gitlab-source-url">GitLab 实例地址</label>
        <input
          id="gitlab-source-url"
          v-model="url"
          type="url"
          class="mono"
          required
          placeholder="https://gitlab.example.com"
          :disabled="busy"
        />
      </div>

      <div class="field">
        <label class="field-label" for="gitlab-source-groups">组路径（可选）</label>
        <input
          id="gitlab-source-groups"
          v-model="groups"
          type="text"
          class="mono"
          placeholder="backend, platform/services"
          :disabled="busy"
        />
        <span class="field-hint">包含子组；留空时同步该账号作为成员加入的所有项目。</span>
      </div>

      <div class="field">
        <label class="field-label" for="gitlab-source-token">访问令牌</label>
        <input
          id="gitlab-source-token"
          v-model="token"
          type="password"
          class="mono"
          autocomplete="new-password"
          :required="!isEdit"
          :placeholder="isEdit ? '留空沿用；变更实例地址须重新填写' : '需要 read_api 和 read_repository 权限'"
          :disabled="busy"
        />
      </div>
    </form>

    <div v-if="preview.length > 0" class="stack-sm">
      <h3>可同步项目预览（{{ preview.length }}）</h3>
      <div class="panel">
        <div
          v-for="path in preview"
          :key="path"
          class="panel-list-item mono text-xs"
        >
          <span class="truncate">{{ path }}</span>
        </div>
      </div>
    </div>

    <template #footer>
      <button
        type="button"
        class="btn mr-auto"
        :disabled="busy || !writable"
        @click="submit(true)"
      >
        {{ busy ? '测试中…' : '测试连接' }}
      </button>
      <button type="button" class="btn" :disabled="busy" @click="emit('close')">
        取消
      </button>
      <button
        type="submit"
        form="gitlab-source-form"
        class="btn btn-primary"
        :disabled="busy || !writable"
      >
        {{ busy ? '保存中…' : '保存来源' }}
      </button>
    </template>
  </SlideDrawer>
</template>
