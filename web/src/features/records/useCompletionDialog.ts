import { reactive } from 'vue';
import { updateRecord } from '../../api/modules';
import type { RecordDetail } from '../../api/types';
import type { CompletionItemLite } from '../../components/record/CompletionDialog.vue';
import { notifyRecordsChanged } from './recordCache';

export function useCompletionDialog(options: { onApplied?: (item: RecordDetail) => void } = {}) {
  const completionState = reactive<{ open: boolean; item: CompletionItemLite | null }>({
    open: false,
    item: null,
  });

  let extraChanges: Record<string, unknown> = {};
  let perCallApplied: ((item: RecordDetail) => void) | undefined;

  function requestCompletion(
    item: CompletionItemLite,
    extra: Record<string, unknown> = {},
    onApplied?: (item: RecordDetail) => void,
  ) {
    extraChanges = { ...extra };
    perCallApplied = onApplied;
    completionState.item = item;
    completionState.open = true;
  }

  async function submitCompletion(
    fields: Record<string, unknown>,
    acknowledgements: Array<{ type: string; id: number }>,
  ) {
    const target = completionState.item;
    if (!target) throw new Error('缺少完成目标');
    const changes: Record<string, unknown> = { ...extraChanges, ...fields };
    if (target.kind === 'task' || target.kind === 'agenda') changes.status = 'done';
    if (target.kind === 'risk' && changes.status !== 'resolved' && changes.status !== 'ignored') {
      throw new Error('风险完成方式须为已解决或已忽略');
    }
    const res = await updateRecord(target.kind, target.id, changes, { acknowledgements });
    const updated = res.data.item;
    notifyRecordsChanged({ upserts: [updated], workspaceRevision: res.revision ?? undefined, source: 'completion' });
    options.onApplied?.(updated);
    perCallApplied?.(updated);
    return updated;
  }

  return { completionState, requestCompletion, submitCompletion };
}
