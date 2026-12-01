import { readonly, ref } from 'vue';
import type { ToastState } from '@/types/ui';

const toastState = ref<ToastState>({
  visible: false,
  message: '',
  tone: 'default',
});

let hideTimer: ReturnType<typeof setTimeout> | null = null;

export function useToast() {
  function showToast(
    message: string,
    opts?: { tone?: 'default' | 'error'; durationMs?: number },
  ): void {
    toastState.value = {
      visible: true,
      message,
      tone: opts?.tone ?? 'default',
    };
    if (hideTimer !== null) {
      clearTimeout(hideTimer);
    }
    hideTimer = setTimeout(() => {
      toastState.value = {
        ...toastState.value,
        visible: false,
      };
      hideTimer = null;
    }, opts?.durationMs ?? 2600);
  }

  function hideToast(): void {
    if (hideTimer !== null) {
      clearTimeout(hideTimer);
      hideTimer = null;
    }
    toastState.value = {
      ...toastState.value,
      visible: false,
    };
  }

  async function copyText(text: string, label = ''): Promise<boolean> {
    try {
      if (navigator.clipboard && navigator.clipboard.writeText) {
        await navigator.clipboard.writeText(text);
        showToast(`已复制${label}`);
        return true;
      }
    } catch {
      // fall through
    }
    showToast(`复制失败，请手动复制${label}`, { tone: 'error' });
    return false;
  }

  return {
    toastState: readonly(toastState),
    showToast,
    hideToast,
    copyText,
  };
}
