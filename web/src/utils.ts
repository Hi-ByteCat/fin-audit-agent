export const STATUS_TYPE: Record<string, 'success' | 'danger' | 'warning' | 'info' | 'primary'> = {
  submitted: 'info',
  in_review: 'primary',
  approved: 'success',
  rejected: 'danger',
  pending_materials: 'warning',
  pending_human: 'warning',
  paid: 'success',
}

export const DECISION_LABEL: Record<string, string> = {
  approve: '通过',
  reject: '驳回',
  request_materials: '退回补充材料',
  escalate: '转人工复核',
}

export const DECISION_TYPE: Record<string, 'success' | 'danger' | 'warning' | 'info'> = {
  approve: 'success',
  reject: 'danger',
  request_materials: 'warning',
  escalate: 'info',
}

export const CHECK_LABEL: Record<string, string> = { pass: '通过', fail: '不通过', uncertain: '无法确认' }

export const CONF_LABEL: Record<string, string> = {
  high: '高可信',
  medium: '中可信',
  low: '低可信',
  unverified: '未核对',
  corrected: '已核实更正',
  missing: '未读出',
}

export const MODE_LABEL: Record<string, string> = { agent: 'Agent', rules: '仅规则', llm_only: '仅大模型' }

export const SUBTYPES = [
  { value: 'travel', label: '差旅费' },
  { value: 'office', label: '办公费' },
  { value: 'entertain', label: '业务招待费' },
  { value: 'meeting', label: '会议费' },
  { value: 'telecom', label: '通讯费' },
  { value: 'taxi', label: '市内交通费' },
  { value: 'payment', label: '采购付款' },
]

export const STATUSES = [
  { value: 'submitted', label: '待审核' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
  { value: 'pending_materials', label: '待补材料' },
  { value: 'pending_human', label: '待人工复核' },
]

export const money = (v: number | null | undefined) =>
  v === null || v === undefined ? '' : `¥${v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export const pct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`)

export const shortTime = (s: string) => s.replace('T', ' ').slice(0, 19)
