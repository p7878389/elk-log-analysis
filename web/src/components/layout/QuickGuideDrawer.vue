<script setup lang="ts">
import { computed } from 'vue';
import AppIcon from '@/components/ui/AppIcon.vue';
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import SlideDrawer from '@/components/ui/SlideDrawer.vue';
import StatusBadge from '@/components/ui/StatusBadge.vue';
import { useAuth } from '@/composables/useAuth';
import { useNav } from '@/composables/useNav';
import { useToast } from '@/composables/useToast';
import { pickDefaultMcpBaseUrl } from '@/views/system/mcpInstallers';

defineProps<{
  canGoBack: boolean;
}>();

const emit = defineEmits<{
  (e: 'close'): void;
  (e: 'back'): void;
}>();

const { user, writeEnabled, writeHint, mcpBaseUrl, gitnexusEnabled } = useAuth();
const { navigate, openOpLog, goToDoctorAndRun, shellMeta } = useNav();
const { copyText } = useToast();

const effectiveMcpBaseUrl = computed(() => {
  const origin = typeof window !== 'undefined' ? window.location.origin : '';
  return pickDefaultMcpBaseUrl(mcpBaseUrl.value, origin);
});

const mcpEndpointUrl = computed(() => `${effectiveMcpBaseUrl.value}/mcp`);

const gitnexusEndpointUrl = computed(() => `${effectiveMcpBaseUrl.value}/gitnexus/mcp`);

const LUCENE_EXAMPLES: ReadonlyArray<{ label: string; query: string }> = [
  { label: '接口报错 + 关键词', query: '"/api/order/create" AND 500' },
  { label: '字段精确过滤', query: 'level:ERROR AND message:"Connection refused"' },
  { label: '慢请求耗时筛选', query: 'duration:>3000' },
  { label: '异常类通配', query: 'exception_class:*Exception' },
];

function goMembers(): void {
  emit('close');
  navigate('system', { systemTab: 'members' });
}

function goEnvs(): void {
  emit('close');
  navigate('system', { systemTab: 'envs' });
}

function goWorkbench(): void {
  emit('close');
  navigate('workbench', { workbenchMode: 'search' });
}

function goStorageRepos(): void {
  emit('close');
  navigate('storage', { storageTab: 'repos' });
}

function goAuditCalls(): void {
  emit('close');
  navigate('audit', { auditTab: 'calls' });
}

function runDoctor(): void {
  emit('close');
  goToDoctorAndRun();
}
</script>

<template>
  <SlideDrawer
    embedded
    title="控制台使用指南"
    :can-go-back="canGoBack"
    @close="emit('close')"
    @back="emit('back')"
  >
    <NoticeBanner v-if="!writeEnabled" tone="warn">
      当前控制台处于<strong>只读保护模式</strong>：创建成员、轮换 Token、修改环境与清理操作会被禁用。
      <span v-if="writeHint">{{ writeHint }}</span>
    </NoticeBanner>

    <!-- 当前实例与权限 -->
    <section class="panel panel-pad stack-sm">
      <div class="flex justify-between gap-2">
        <strong>当前实例与账号权限</strong>
        <div class="flex gap-1">
          <StatusBadge :tone="writeEnabled ? 'success' : 'warning'" dot>
            {{ writeEnabled ? '写操作已启用' : '只读模式' }}
          </StatusBadge>
          <StatusBadge
            v-if="gitnexusEnabled"
            :tone="shellMeta.gitnexusOnline ? 'success' : 'error'"
            dot
          >
            {{ shellMeta.gitnexusOnline ? 'GitNexus 在线' : 'GitNexus 离线' }}
          </StatusBadge>
        </div>
      </div>

      <div class="guide-kv-list">
        <div class="guide-kv-row">
          <span class="muted text-xs">当前管理员</span>
          <div class="flex gap-1">
            <span class="mono text-sm">{{ user?.name || 'admin' }}</span>
            <StatusBadge :tone="user?.code ? 'info' : 'muted'">code 源码</StatusBadge>
            <StatusBadge :tone="user?.prod ? 'warning' : 'muted'">prod 生产</StatusBadge>
            <StatusBadge :tone="user?.admin ? 'success' : 'muted'">admin 管理</StatusBadge>
          </div>
        </div>

        <div class="guide-kv-row">
          <span class="muted text-xs">ELK MCP 接入地址</span>
          <div class="flex gap-1-5 min-w-0">
            <code class="guide-code-inline truncate">{{ mcpEndpointUrl }}</code>
            <button
              type="button"
              class="btn btn-sm btn-ghost shrink-0"
              @click="copyText(mcpEndpointUrl, 'MCP 接入地址')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制</span>
            </button>
          </div>
        </div>

        <div v-if="gitnexusEnabled" class="guide-kv-row">
          <span class="muted text-xs">GitNexus 远程地址</span>
          <div class="flex gap-1-5 min-w-0">
            <code class="guide-code-inline truncate">{{ gitnexusEndpointUrl }}</code>
            <button
              type="button"
              class="btn btn-sm btn-ghost shrink-0"
              @click="copyText(gitnexusEndpointUrl, 'GitNexus 地址')"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制</span>
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- 1. 团队成员接入 -->
    <section class="panel">
      <div class="panel-head">
        <strong>1. 给团队成员开通接入（3 步）</strong>
        <button type="button" class="btn btn-sm" @click="goMembers">
          前往成员管理
        </button>
      </div>
      <div class="panel-pad stack-sm">
        <ol class="guide-steps">
          <li>
            <strong>创建成员并分配权限</strong>：在「成员与诊断 → 成员管理」新增成员。普通开发勾选
            <code>code</code>（查源码）即可；按需再勾选 <code>prod</code>（查生产日志）。
          </li>
          <li>
            <strong>复制一键接入指引</strong>：保存后弹窗会自动生成 Claude Code、Codex、Cursor、CC
            Switch 等配置，点击「复制完整成员安装指引」发给成员即可。
          </li>
          <li>
            <strong>历史 Token 补录说明</strong>：早期迁移成员若未保存明文，点击列表右侧进入「Token
            明文 → 补录当前 Token 原文」校验一次即可恢复一键复制。
          </li>
        </ol>
      </div>
    </section>

    <!-- 2. 排障工作台速查 -->
    <section class="panel">
      <div class="panel-head">
        <strong>2. 排障工作台联动与 Lucene 速查</strong>
        <button type="button" class="btn btn-sm" @click="goWorkbench">
          打开排障工作台
        </button>
      </div>
      <div class="panel-pad stack-sm">
        <p class="muted text-sm">
          标准链路：<strong>搜日志</strong>（定位报错并提取 <code>traceId</code>）→
          <strong>查链路</strong>（串联完整请求日志）→
          <strong>定位源码</strong>（根据 Pod/Host 自动准备只读 Worktree 与 GitNexus 索引）。工作台支持按
          <kbd class="guide-kbd">/</kbd> 快速聚焦搜索框，高级工具中的 DSL 仅允许只读的
          <code>_search</code> / <code>_count</code>。
        </p>

        <div class="guide-snippet-list">
          <div
            v-for="item in LUCENE_EXAMPLES"
            :key="item.query"
            class="guide-snippet-row"
          >
            <div class="stack-xs min-w-0 flex-1">
              <span class="text-xs muted">{{ item.label }}</span>
              <code class="guide-code-inline truncate">{{ item.query }}</code>
            </div>
            <button
              type="button"
              class="btn btn-sm btn-ghost shrink-0"
              @click="copyText(item.query, item.label)"
            >
              <AppIcon name="copy" size="sm" />
              <span>复制</span>
            </button>
          </div>
        </div>
      </div>
    </section>

    <!-- 3. 常见异常排查索引 -->
    <section class="panel">
      <div class="panel-head">
        <strong>3. 常见异常排查索引</strong>
      </div>
      <div class="panel-list-item clickable" @click="runDoctor">
        <div class="stack-xs min-w-0">
          <strong>ELK 环境连不上或总览显示异常</strong>
          <span class="muted text-xs">一键运行系统自检（Doctor），核查连通性、字段映射与凭据</span>
        </div>
        <span class="badge badge-info shrink-0">运行 Doctor →</span>
      </div>
      <div class="panel-list-item clickable" @click="goEnvs">
        <div class="stack-xs min-w-0">
          <strong>生产环境默认不探测 / 需要二次确认</strong>
          <span class="muted text-xs">安全护栏设计：生产环境仅在手动点击探测或明确确认后查询</span>
        </div>
        <span class="badge shrink-0">查看环境 →</span>
      </div>
      <div class="panel-list-item clickable" @click="openOpLog('gitnexus-mcp.log')">
        <div class="stack-xs min-w-0">
          <strong>GitNexus 显示离线或调用链无法查询</strong>
          <span class="muted text-xs">查看托管进程日志 gitnexus-mcp.log 定位启动或端口异常</span>
        </div>
        <span class="badge shrink-0">进程日志 →</span>
      </div>
      <div class="panel-list-item clickable" @click="goStorageRepos">
        <div class="stack-xs min-w-0">
          <strong>代码仓库未同步、版本过旧或磁盘占用过高</strong>
          <span class="muted text-xs">在「存储与仓库」手动触发同步，或执行 Worktree 过期清理（GC）</span>
        </div>
        <span class="badge shrink-0">存储与仓库 →</span>
      </div>
      <div class="panel-list-item clickable" @click="goAuditCalls">
        <div class="stack-xs min-w-0">
          <strong>成员调用失败或需要追溯生产查询记录</strong>
          <span class="muted text-xs">在「审计与日志」筛选成员、环境与耗时，回溯请求参数与报错详情</span>
        </div>
        <span class="badge shrink-0">审计明细 →</span>
      </div>
    </section>

    <template #footer>
      <button type="button" class="btn btn-sm" @click="emit('close')">关闭</button>
    </template>
  </SlideDrawer>
</template>

<style scoped>
.guide-kv-list {
  display: flex;
  flex-direction: column;
  gap: 8px;
}

.guide-kv-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  flex-wrap: wrap;
}

.guide-code-inline {
  font-family: var(--font-mono);
  font-size: 12px;
  padding: 2px 6px;
  border-radius: var(--radius-sm);
  background: var(--bg);
  border: 1px solid var(--border);
  color: var(--fg);
  max-width: 100%;
}

.guide-steps {
  margin: 0;
  padding-left: 18px;
  display: flex;
  flex-direction: column;
  gap: 8px;
  font-size: 13px;
  line-height: 1.55;
  color: var(--fg-muted);
}

.guide-steps strong {
  color: var(--fg);
}

.guide-snippet-list {
  display: flex;
  flex-direction: column;
  gap: 6px;
}

.guide-snippet-row {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: 10px;
  padding: 8px 10px;
  border-radius: var(--radius-md);
  border: 1px solid var(--border);
  background: var(--bg);
}

.guide-kbd {
  display: inline-block;
  padding: 0 5px;
  font-family: var(--font-mono);
  font-size: 11px;
  line-height: 1.6;
  border: 1px solid var(--border);
  border-radius: var(--radius-sm);
  background: var(--bg);
  color: var(--fg);
}
</style>
