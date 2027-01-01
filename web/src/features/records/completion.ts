export interface CompletionItemLite {
  kind: string;
  id: number;
  title: string;
  detail?: string | null;
  desc?: string | null;
  description?: string | null;
  action?: string | null;
  due_date?: string | null;
  actual_date?: string | null;
  result?: string | null;
  done_date?: string | null;
  conclusion?: string | null;
  resolved_at?: string | null;
  note?: string | null;
}
