<script setup lang="ts">
import NoticeBanner from '@/components/ui/NoticeBanner.vue';
import { useAuth } from '@/composables/useAuth';
import { useNav } from '@/composables/useNav';
import AppSidebar from './AppSidebar.vue';
import AppTopbar from './AppTopbar.vue';

const { writeEnabled, writeHint, writeOriginSource } = useAuth();
const { bigScreenMode } = useNav();
</script>

<template>
  <div id="app-shell" class="shell" :class="{ 'bigscreen-mode': bigScreenMode }">
    <AppSidebar />
    <div class="workspace">
      <AppTopbar />
      <div v-if="!writeEnabled" class="shell-banner">
        <NoticeBanner tone="warn">
          <strong>当前控制台为只读模式（Origin 写保护未就绪 · {{ writeOriginSource }}）</strong>
          <span>
            {{ writeHint || '请配置 ELK_HTTP_ADMIN_ORIGIN 或 ELK_DOMAIN 后重试管理写操作。' }}
          </span>
        </NoticeBanner>
      </div>
      <main id="main" class="main">
        <slot />
      </main>
    </div>
  </div>
</template>
