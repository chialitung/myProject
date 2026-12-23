export const REASON_CODE_LABELS: Record<string, string> = {
  numeric_mismatch: '数字与原文不一致',
  deadline_weakened: '原句时限词未保留',
  negation_flip_suspected: '否定含义可能反转',
  evidence_not_found: '原文未找到引用片段',
  invalid_enum: '类型或状态枚举非法',
  invalid_reference_id: '引用编号不在现有列表',
  invalid_date: '日期格式无效',
  invalid_field_type: '字段类型不正确',
  domain_validation: '领域规则预检未通过',
  invalid_item_type: '候选结构不是对象',
  item_exception: '候选解析异常',
  id_normalized: '引用编号已规范转换',
  ungrounded_number: '数字缺少事实依据',
  precheck_conflict: '与现有数据冲突',
  local_precheck_failed: '本地预检未通过',
};

export function reasonLabel(code: string, fallbackMessage?: string): string {
  return REASON_CODE_LABELS[code] ?? (fallbackMessage && fallbackMessage.trim() ? fallbackMessage : code || '待人工核对');
}
