import { reactive } from 'vue';
import type { RecordKind } from '../../api/types';

export const createDialogState = reactive({
  open: false,
  kind: 'task' as RecordKind,
  prefill: {} as Record<string, unknown>,
  nonce: 0,
});

export function openCreateDialog(kind: RecordKind = 'task', prefill: Record<string, unknown> = {}) {
  createDialogState.kind = kind;
  createDialogState.prefill = { ...prefill };
  createDialogState.nonce += 1;
  createDialogState.open = true;
}

export function closeCreateDialog() {
  createDialogState.open = false;
}
