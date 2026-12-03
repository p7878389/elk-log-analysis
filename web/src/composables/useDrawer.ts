import { computed, readonly, ref } from 'vue';
import type { CallItem, ElkEnvConfigItem, GitLabSourceItem, TokenMember } from '@/types/api';
import type { DrawerEntry, DrawerPayloadMap, DrawerType } from '@/types/ui';

const stack = ref<DrawerEntry[]>([]);

export function useDrawer() {
  const isOpen = computed(() => stack.value.length > 0);
  const current = computed<DrawerEntry | null>(() =>
    stack.value.length > 0 ? stack.value[stack.value.length - 1] : null,
  );
  const canGoBack = computed(() => stack.value.length > 1);

  function open<T extends DrawerType>(type: T, data: DrawerPayloadMap[T]): void {
    stack.value = [{ type, data } as DrawerEntry];
  }

  function push<T extends DrawerType>(type: T, data: DrawerPayloadMap[T]): void {
    stack.value = [...stack.value, { type, data } as DrawerEntry];
  }

  function replace<T extends DrawerType>(type: T, data: DrawerPayloadMap[T]): void {
    if (stack.value.length === 0) {
      stack.value = [{ type, data } as DrawerEntry];
      return;
    }
    stack.value = [...stack.value.slice(0, -1), { type, data } as DrawerEntry];
  }

  function back(): void {
    if (stack.value.length > 1) {
      stack.value = stack.value.slice(0, -1);
    } else {
      stack.value = [];
    }
  }

  function close(): void {
    stack.value = [];
  }

  function openTasksDrawer(): void {
    open('tasks', {});
  }

  function openTaskDetailDrawer(taskId: string): void {
    if (current.value?.type === 'tasks') {
      push('task-detail', { taskId });
    } else {
      stack.value = [
        { type: 'tasks', data: {} },
        { type: 'task-detail', data: { taskId } },
      ];
    }
  }

  function openGcDrawer(opts: DrawerPayloadMap['gc'] = {}): void {
    open('gc', opts);
  }

  function openCallDetailDrawer(callId: string, call?: CallItem): void {
    open('call-detail', { callId, call });
  }

  function openMemberFormDrawer(
    member?: TokenMember | null,
    onSaved?: () => void,
  ): void {
    open('member-form', { member: member ?? null, onSaved });
  }

  function openMemberTokenDrawer(payload: DrawerPayloadMap['member-token']): void {
    open('member-token', payload);
  }

  function openGitLabSourceDrawer(
    source?: GitLabSourceItem | null,
    onSaved?: (msg: string) => void,
  ): void {
    open('gitlab-source', { source: source ?? null, onSaved });
  }

  function openEnvFormDrawer(
    env?: ElkEnvConfigItem | null,
    onSaved?: () => void,
  ): void {
    open('env-form', { env: env ?? null, onSaved });
  }

  function openTokenRevealDrawer(payload: DrawerPayloadMap['token-reveal']): void {
    replace('token-reveal', payload);
  }

  function openCloneDrawer(onSubmitted?: () => void): void {
    open('clone', { onSubmitted });
  }

  function openPrepareDrawer(opts: DrawerPayloadMap['prepare'] = {}): void {
    open('prepare', opts);
  }

  function openChangePasswordDrawer(): void {
    open('change-password', {});
  }

  function openQuickGuideDrawer(): void {
    open('quick-guide', {});
  }

  return {
    stack: readonly(stack),
    isOpen,
    current,
    canGoBack,
    open,
    push,
    replace,
    back,
    close,
    openTasksDrawer,
    openTaskDetailDrawer,
    openGcDrawer,
    openCallDetailDrawer,
    openMemberFormDrawer,
    openMemberTokenDrawer,
    openGitLabSourceDrawer,
    openEnvFormDrawer,
    openTokenRevealDrawer,
    openCloneDrawer,
    openPrepareDrawer,
    openChangePasswordDrawer,
    openQuickGuideDrawer,
  };
}
