<script setup lang="ts">
import { computed, onMounted, ref, watch } from 'vue';
import {
  ApiError,
  deleteToken,
  formatApiError,
  getTokens,
  patchToken,
} from '@/api/client';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useConfirm } from '@/composables/useConfirm';
import { useDrawer } from '@/composables/useDrawer';
import { useFormat } from '@/composables/useFormat';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import type { LogCoverage, TokenMember } from '@/types/api';

const props = withDefaults(
  defineProps<{
    refreshKey?: number;
  }>(),
  {
    refreshKey: 0,
  },
);

const emit = defineEmits<{
  (e: 'update:count', count: number): void;
}>();

const { user, authMode, writeEnabled, tokensStorage } = useAuth();
const { confirm } = useConfirm();
const { openMemberFormDrawer, openMemberTokenDrawer } = useDrawer();
const { openTokenReveal } = useNav();
const { showToast } = useToast();
const { formatDateTime, formatNumber, formatRelativeTime } = useFormat();

const loading = ref(false);
const busyName = ref<string | null>(null);
const error = ref<string | null>(null);
const members = ref<TokenMember[]>([]);
const coverage = ref<LogCoverage | null>(null);

const activeAdminCount = computed(
  () => members.value.filter((m) => m.admin && !m.disabled).length,
);

const isPartialCoverage = computed(() =>
  Boolean(coverage.value && (coverage.value.rotated_truncated || coverage.value.status === 'partial')),
);

function isSelf(m: TokenMember): boolean {
  return Boolean(user.value && m.name === user.value.name);
}

function isLastActiveAdmin(m: TokenMember): boolean {
  return m.admin && !m.disabled && activeAdminCount.value <= 1;
}

function sourceLabel(source: TokenMember['source']): string {
  if (source === 'file') return 'tokens.json';
  if (source === 'env') return 'ENV 只读';
  return '旧版配置';
}

async function fetchMembers(): Promise<void> {
  loading.value = true;
  error.value = null;
  try {
    const res = await getTokens();
    members.value = res.items ?? [];
    coverage.value = res.coverage ?? null;
    emit('update:count', members.value.length);
  } catch (err) {
    error.value = formatApiError(err, '获取成员权限列表失败');
  } finally {
    loading.value = false;
  }
}

function handleInspectToken(m: TokenMember): void {
  openMemberTokenDrawer({
    member: m,
    onSaved: () => { void fetchMembers(); },
    onEdit: handleEdit,
    onRotate: (member, snippetOnly) => {
      void handleRotate(member, snippetOnly);
    },
  });
}

function handleEdit(m: TokenMember): void {
  openMemberFormDrawer(m, () => {
    void fetchMembers();
  });
}

async function handleRotate(m: TokenMember, snippetOnly = false): Promise<void> {
  const ok = await confirm({
    title: snippetOnly ? `为 ${m.name} 生成迁移片段` : `轮换 ${m.name} 的 Token`,
    desc: snippetOnly
      ? '该成员由环境变量托管，将生成新的 Token 与 tokens.json 配置片段（不会修改当前运行状态）。'
      : '轮换后会立即生成全新 Token 并覆盖 SHA-256，旧 Token 在下一次请求即失效。',
    confirmText: snippetOnly ? '生成片段' : '确认轮换',
    danger: !snippetOnly,
    note:
      authMode.value === 'bearer' && isSelf(m) && !snippetOnly
        ? '注意：你正在轮换当前登录账号的 Token，轮换后需使用新 Token 重新登录。'
        : undefined,
  });
  if (!ok) return;

  busyName.value = m.name;
  try {
    const res = await patchToken(m.name, {
      version: m.version,
      rotate: true,
      snippet_only: snippetOnly || undefined,
    });
    openTokenReveal({
      name: res.name,
      applied: res.applied,
      token: res.token ?? '',
      code: m.code,
      prod: m.prod,
      admin: m.admin,
      clients: res.clients,
      snippet: res.snippet,
    });
    await fetchMembers();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 409 || err.status === 428)) {
      showToast(`${formatApiError(err, '成员配置已被并发修改')}，已自动刷新列表`, { tone: 'error' });
      await fetchMembers();
    } else {
      showToast(formatApiError(err, '轮换 Token 失败'), { tone: 'error' });
    }
  } finally {
    busyName.value = null;
  }
}

async function handleDelete(m: TokenMember): Promise<void> {
  if (isSelf(m)) {
    showToast('保护拦截：不能删除当前登录的管理员账号', { tone: 'error' });
    return;
  }
  if (isLastActiveAdmin(m)) {
    showToast('保护拦截：不能删除最后一名有效管理员', { tone: 'error' });
    return;
  }

  const ok = await confirm({
    title: `删除成员 ${m.name}`,
    desc: `删除后成员 ${m.name} 将立即失去所有 MCP 与控制台访问权限，操作会写入管理变更审计。`,
    confirmText: '确认删除',
    danger: true,
  });
  if (!ok) return;

  busyName.value = m.name;
  try {
    await deleteToken(m.name, { version: m.version });
    showToast(`已删除成员 ${m.name}`);
    await fetchMembers();
  } catch (err) {
    if (err instanceof ApiError && (err.status === 409 || err.status === 428)) {
      showToast(`${formatApiError(err, '成员状态已变更或受保护')}，已自动刷新列表`, { tone: 'error' });
      await fetchMembers();
    } else {
      showToast(formatApiError(err, '删除成员失败'), { tone: 'error' });
    }
  } finally {
    busyName.value = null;
  }
}

watch(
  () => props.refreshKey,
  () => {
    void fetchMembers();
  },
);

onMounted(() => {
  void fetchMembers();
});
</script>

<template>
  <div class="stack">
    <NoticeBanner v-if="tokensStorage.writable">
      <span>
        存储模式：<strong class="mono">{{ tokensStorage.path || '/data/tokens.json' }}</strong>（原子写入 · 热生效，SHA-256 鉴权，凭据加密保存），并与 <span class="mono">ELK_HTTP_TOKENS</span> 环境变量只读合并
      </span>
      <template #actions>
        <span class="subtle text-xs">系统自动保护最后一名有效管理员</span>
      </template>
    </NoticeBanner>

    <NoticeBanner v-else tone="warn">
      <span>
        只读片段模式：{{ tokensStorage.reason || '当前 tokens.json 不可写或未启用' }}
        <template v-if="tokensStorage.path">（路径：<span class="mono">{{ tokensStorage.path }}</span>）</template>
        。新增/轮换将生成可复制的 <span class="mono">tokens.json</span> 片段供手动更新。
      </span>
    </NoticeBanner>

    <NoticeBanner v-if="error" tone="error">
      <span>{{ error }}</span>
      <template #actions>
        <button type="button" class="btn btn-sm" @click="fetchMembers">重试</button>
      </template>
    </NoticeBanner>

    <section class="panel">
      <div class="panel-head">
        <div class="flex">
          <h2>成员与 Token 列表</h2>
          <span v-if="isPartialCoverage && coverage" class="subtle text-xs">
            活跃统计：{{ coverage.label }}
          </span>
        </div>
        <button
          type="button"
          class="btn btn-sm"
          :disabled="loading"
          @click="fetchMembers"
        >
          <AppIcon name="refresh" size="sm" />
          <span>{{ loading ? '加载中…' : '刷新' }}</span>
        </button>
      </div>

      <div class="table-wrap">
        <table>
          <thead>
            <tr>
              <th>成员名</th>
              <th>配置来源</th>
              <th>SHA-256 指纹</th>
              <th>权限</th>
              <th>状态</th>
              <th>近 7 天活跃</th>
              <th class="text-right">操作</th>
            </tr>
          </thead>
          <tbody>
            <tr v-if="loading && members.length === 0">
              <td colspan="7" class="empty-state">正在加载成员权限…</td>
            </tr>
            <tr v-else-if="members.length === 0">
              <td colspan="7" class="empty-state">暂无已配置的成员 Token</td>
            </tr>
            <tr
              v-for="m in members"
              :key="`${m.source}:${m.name}`"
              class="clickable"
              @click="handleInspectToken(m)"
            >
              <td class="mono whitespace-nowrap">
                <strong>{{ m.name }}</strong>
                <span v-if="isSelf(m)" class="subtle font-normal"> (我)</span>
              </td>
              <td class="whitespace-nowrap">
                <StatusBadge :tone="m.source === 'file' ? 'default' : 'warning'">
                  {{ sourceLabel(m.source) }}
                </StatusBadge>
              </td>
              <td class="mono subtle whitespace-nowrap" :title="m.sha256 || m.fingerprint">
                {{ m.fingerprint ? `${m.fingerprint}…` : '—' }}
              </td>
              <td>
                <div class="flex gap-1">
                  <StatusBadge v-if="m.admin" tone="info">admin</StatusBadge>
                  <StatusBadge v-if="m.prod" tone="error">prod</StatusBadge>
                  <StatusBadge v-if="m.code" tone="success">code</StatusBadge>
                  <span v-if="!m.admin && !m.prod && !m.code" class="subtle text-sm">
                    基础只读
                  </span>
                </div>
              </td>
              <td class="whitespace-nowrap">
                <StatusBadge v-if="m.disabled" tone="error">已禁用</StatusBadge>
                <StatusBadge v-else tone="success" dot>启用</StatusBadge>
              </td>
              <td
                class="mono muted num whitespace-nowrap"
                :title="m.last_seen ? formatDateTime(m.last_seen) : '暂无记录'"
              >
                {{ formatNumber(m.calls) }} 次 · {{ m.last_seen ? formatRelativeTime(m.last_seen) : '暂无记录' }}
              </td>
              <td class="text-right whitespace-nowrap" @click.stop>
                <div v-if="m.source === 'file'" class="flex justify-end gap-2-5">
                  <button
                    type="button"
                    class="btn-link"
                    :disabled="busyName === m.name"
                    @click="handleInspectToken(m)"
                  >
                    查看 Token
                  </button>
                  <button
                    type="button"
                    class="btn-link"
                    :disabled="!writeEnabled || busyName === m.name"
                    @click="handleEdit(m)"
                  >
                    编辑
                  </button>
                  <button
                    type="button"
                    class="btn-link"
                    :disabled="!writeEnabled || busyName === m.name"
                    @click="handleRotate(m, false)"
                  >
                    轮换
                  </button>
                  <button
                    type="button"
                    class="btn-link btn-link-danger"
                    :disabled="!writeEnabled || busyName === m.name || isSelf(m) || isLastActiveAdmin(m)"
                    :title="
                      isSelf(m)
                        ? '不能删除当前登录账号'
                        : isLastActiveAdmin(m)
                          ? '不能删除最后一名有效管理员'
                          : '删除成员'
                    "
                    @click="handleDelete(m)"
                  >
                    删除
                  </button>
                </div>
                <div v-else class="flex justify-end gap-2-5">
                  <button
                    type="button"
                    class="btn-link"
                    :disabled="busyName === m.name"
                    @click="handleInspectToken(m)"
                  >
                    查看 Token
                  </button>
                  <button
                    v-if="writeEnabled"
                    type="button"
                    class="btn-link"
                    :disabled="busyName === m.name"
                    @click="handleRotate(m, true)"
                  >
                    导出片段
                  </button>
                </div>
              </td>
            </tr>
          </tbody>
        </table>
      </div>
    </section>
  </div>
</template>
