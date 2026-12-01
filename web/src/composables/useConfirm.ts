import { readonly, ref } from 'vue';
import type { ConfirmOptions } from '@/types/ui';

const isOpen = ref(false);
const options = ref<ConfirmOptions>({
  title: '确认操作',
  desc: '',
  confirmText: '确认',
  cancelText: '取消',
  danger: false,
});

let pendingResolver: ((confirmed: boolean) => void) | null = null;

export function useConfirm() {
  function confirm(opts: ConfirmOptions): Promise<boolean> {
    if (pendingResolver) {
      pendingResolver(false);
      pendingResolver = null;
    }
    options.value = {
      title: opts.title,
      desc: opts.desc,
      confirmText: opts.confirmText ?? '确认',
      cancelText: opts.cancelText ?? '取消',
      danger: Boolean(opts.danger),
      note: opts.note,
    };
    isOpen.value = true;
    return new Promise<boolean>((resolve) => {
      pendingResolver = resolve;
    });
  }

  function resolveConfirm(accepted: boolean): void {
    isOpen.value = false;
    const resolver = pendingResolver;
    pendingResolver = null;
    if (resolver) {
      resolver(accepted);
    }
  }

  return {
    isOpen: readonly(isOpen),
    options: readonly(options),
    confirm,
    resolveConfirm,
  };
}
