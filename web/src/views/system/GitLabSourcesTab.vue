<script setup lang="ts">
import { computed, onMounted, ref } from 'vue';
import { adminFetch, formatApiError } from '@/api/client';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useTasks } from '@/composables/useTasks';
import type { AdminTask } from '@/types/api';

interface Source { id: string; name: string; url: string; groups: string; state: string; finished: string | null }
const blank = () => ({ id: '', name: '', url: '', groups: '', token: '' });
const draft = ref(blank());
const editing = ref(false);
const items = ref<Source[]>([]);
const environment = ref('');
const busy = ref(false);
const message = ref('');
const preview = ref<string[]>([]);
const { user, writeEnabled, writeHint } = useAuth();
const writable = computed(() => writeEnabled.value && user.value?.code);
const { confirm } = useConfirm();
const { dispatchTask } = useTasks();

async function load() {
  const data = await adminFetch<{items: Source[]; environment: string}>('/gitlab/sources');
  items.value = data.items;
  environment.value = data.environment;
}
async function refresh() {
  try { await load(); } catch (e) { message.value = formatApiError(e); }
}
function edit(source?: Source) {
  draft.value = source ? { id: source.id, name: source.name, url: source.url, groups: source.groups, token: '' } : blank();
  preview.value = [];
  message.value = '';
  editing.value = true;
}
function close() {
  editing.value = false;
  draft.value = blank();
}
async function submit(test: boolean) {
  busy.value = true;
  message.value = '';
  preview.value = [];
  try {
    if (test) {
      const res = await adminFetch<{total: number; projects: string[]}>('/gitlab/sources/test', {method:'POST', body:draft.value});
      message.value = `连接成功，可同步 ${res.total} 个项目`;
      preview.value = res.projects;
    } else {
      await adminFetch('/gitlab/sources', {method:'POST', body:draft.value});
      close();
      await load();
      message.value = '来源已保存，下次同步即生效。';
    }
  } catch (e) { message.value = formatApiError(e); }
  finally { busy.value = false; }
}
async function remove(source: Source) {
  if (!await confirm({title: `移除 ${source.name}？`, desc: '将删除此来源的凭据并停止后续同步。已下载的仓库会保留。', confirmText:'移除', danger:true})) return;
  busy.value = true;
  try {
    await adminFetch('/gitlab/sources', {method:'DELETE', body:{id:source.id}});
    await load();
    message.value = '来源已移除。';
  } catch (e) { message.value = formatApiError(e); }
  finally { busy.value = false; }
}
async function sync(source: Source) {
  busy.value = true;
  try {
    await dispatchTask(() => adminFetch<AdminTask>('/repos/sync', {method:'POST', body:{source_id:source.id}}),
      {label:source.name, openDrawer:'detail', onCompleted:refresh});
    await refresh();
  } catch (e) { message.value = formatApiError(e); }
  finally { busy.value = false; }
}
onMounted(refresh);
</script>

<template>
  <section class="panel">
    <div class="panel-head"><h3>GitLab 仓库来源</h3>
      <button class="btn btn-primary" :disabled="!writable || busy || editing" @click="edit()">新增来源</button>
    </div>
    <div class="panel-pad stack">
      <p v-if="!writable" class="muted">{{ writeHint || '配置来源需要源码权限及可写的管理台地址。' }}</p>
      <p v-if="environment">环境变量来源 · {{ environment }}</p>
      <p v-if="!items.length && !environment && !editing" class="muted">添加 GitLab 实例，可按组自动发现并同步仓库。</p>
      <div v-for="item in items" :key="item.id" class="source-row">
        <div><strong>{{ item.name }}</strong><div class="mono">{{ item.url }}</div>
          <small>{{ item.groups || '全部成员项目' }} · Token 已配置 · {{ item.state }} {{ item.finished }}</small></div>
        <div class="flex gap-2"><button class="btn" :disabled="!writable || busy || editing" @click="edit(item)">编辑</button>
          <button class="btn" :disabled="!writable || busy || editing" @click="sync(item)">立即同步</button>
          <button class="btn" :disabled="!writable || busy || editing" @click="remove(item)">移除</button></div>
      </div>
      <form v-if="editing" class="stack source-form" @submit.prevent="submit(false)" @input="preview=[]; message=''">
        <h3>{{ draft.id ? '编辑来源' : '新增来源' }}</h3>
        <label class="field-label">来源名称<input v-model="draft.name" class="input" required maxlength="80" placeholder="例如：研发平台"></label>
        <label class="field-label">GitLab 实例地址<input v-model="draft.url" class="input" required type="url" placeholder="https://gitlab.example.com"></label>
        <label class="field-label">组路径（可选）<input v-model="draft.groups" class="input" placeholder="backend, platform/services"></label>
        <small class="muted">包含子组。留空时同步该账号作为成员加入的项目。</small>
        <label class="field-label">访问令牌<input v-model="draft.token" class="input" type="password" autocomplete="new-password" :required="!draft.id" :placeholder="draft.id ? '留空沿用；变更实例地址须重新填写' : '需要 read_api 和 read_repository 权限'"></label>
        <div class="flex gap-2"><button class="btn" type="button" :disabled="busy" @click="submit(true)">测试连接</button>
          <button class="btn btn-primary" :disabled="busy">保存</button><button type="button" class="btn" :disabled="busy" @click="close()">取消</button></div>
      </form>
      <p v-if="message" role="status">{{ message }}</p>
      <ul v-if="preview.length"><li v-for="path in preview" :key="path" class="mono">{{ path }}</li></ul>
    </div>
  </section>
</template>

<style scoped>
.source-row { display:flex; align-items:center; justify-content:space-between; gap:1rem; flex-wrap:wrap; border-bottom:1px solid var(--border); padding-bottom:.75rem; overflow-wrap:anywhere }
.source-form { max-width:42rem }
.source-form label { display:grid; gap:.35rem }
</style>
