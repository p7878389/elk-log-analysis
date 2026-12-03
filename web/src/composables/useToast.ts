import { readonly, ref } from 'vue';
import type { ToastState } from '@/types/ui';

const toastState = ref<ToastState>({
  visible: false,
  message: '',
  tone: 'default',
});

let hideTimer: ReturnType<typeof setTimeout> | null = null;

function execCommandCopy(text: string): boolean {
  if (typeof document === 'undefined' || !document.body) return false;
  const prevFocus =
    document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const selection = typeof window !== 'undefined' ? window.getSelection() : null;
  const savedRanges: Range[] = [];
  if (selection) {
    for (let i = 0; i < selection.rangeCount; i += 1) {
      savedRanges.push(selection.getRangeAt(i).cloneRange());
    }
  }

  const textarea = document.createElement('textarea');
  textarea.className = 'clipboard-copy-proxy';
  textarea.value = text;
  textarea.setAttribute('readonly', '');
  textarea.setAttribute('aria-hidden', 'true');
  textarea.tabIndex = -1;

  // Mount inside active dialog/drawer when open so modal inertness does not block selection.
  const dialogHost = prevFocus?.closest('[role="dialog"], [role="alertdialog"], dialog');
  const container = dialogHost instanceof HTMLElement ? dialogHost : document.body;
  container.appendChild(textarea);

  let copied = false;
  try {
    textarea.focus({ preventScroll: true });
    textarea.select();
    textarea.setSelectionRange(0, text.length);
    copied = typeof document.execCommand === 'function' && document.execCommand('copy');
  } catch {
    copied = false;
  } finally {
    textarea.remove();
    if (selection) {
      selection.removeAllRanges();
      for (const range of savedRanges) {
        selection.addRange(range);
      }
    }
    if (prevFocus && prevFocus.isConnected) {
      prevFocus.focus({ preventScroll: true });
    }
  }
  return copied;
}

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
    const value = typeof text === 'string' ? text : String(text ?? '');
    if (!value) {
      showToast(`暂无可复制的${label || '内容'}`, { tone: 'error' });
      return false;
    }

    const canUseClipboardApi =
      typeof navigator !== 'undefined' &&
      Boolean(navigator.clipboard?.writeText) &&
      (typeof window === 'undefined' || window.isSecureContext !== false);

    if (canUseClipboardApi) {
      try {
        await navigator.clipboard.writeText(value);
        showToast(`已复制${label}`);
        return true;
      } catch {
        // Fall through to synchronous execCommand fallback.
      }
    }

    if (execCommandCopy(value)) {
      showToast(`已复制${label}`);
      return true;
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
