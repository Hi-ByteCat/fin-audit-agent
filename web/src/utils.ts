import { ref, watch } from 'vue'

/** 是否显示技术细节（核验项编号、工具调用原文、识别可靠度等），记在浏览器里 */
export const tech = ref(localStorage.getItem('fa-tech') === '1')
watch(tech, (v) => localStorage.setItem('fa-tech', v ? '1' : '0'))

export const STATUS_TYPE: Record<string, 'success' | 'danger' | 'warning' | 'info' | 'primary'> = {
  submitted: 'info',
  in_review: 'primary',
  approved: 'success',
  rejected: 'danger',
  pending_materials: 'warning',
  pending_human: 'warning',
  pending_confirm: 'primary',
  paid: 'success',
}

/** 初审给出的建议（审核员确认后才是结论） */
export const SUGGEST_LABEL: Record<string, string> = {
  approve: '建议通过',
  reject: '建议驳回',
  request_materials: '建议退回补材料',
  escalate: '需要你判断',
}

/** 审核员的名字，记在浏览器里 */
export const reviewer = ref(localStorage.getItem('fa-reviewer') || '审核员')
watch(reviewer, (v) => localStorage.setItem('fa-reviewer', v))

/** 风险等级：高风险单据不能批量通过 */
export const RISK_LABEL: Record<string, string> = { high: '高', medium: '中', low: '低' }
export const RISK_TYPE: Record<string, 'danger' | 'warning' | 'info'> = { high: 'danger', medium: 'warning', low: 'info' }

/** 距今多久：“3 分钟前”“2 小时前”“5 天前” */
export const ago = (s: string) => {
  if (!s) return ''
  const m = Math.max(0, Math.round((Date.now() - new Date(s.replace(' ', 'T')).getTime()) / 60000))
  return m < 1 ? '刚刚' : m < 60 ? `${m} 分钟前` : m < 1440 ? `${Math.round(m / 60)} 小时前` : `${Math.round(m / 1440)} 天前`
}

/** 演示控制台：页面上不放演示用的按钮，统一收在这里 */
export const demoOpen = ref(false)
export const dataVersion = ref(0) // 演示控制台改了数据后，页面据此刷新

/** 使用引导：页面第一次打开时自动显示；右上角“使用引导”可以重看 */
export const tourNonce = ref(0)
export function firstVisit(page: string) {
  const k = `fa-tour-${page}`
  if (localStorage.getItem(k)) return false
  localStorage.setItem(k, '1')
  return true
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

export const CHECK_TYPE: Record<string, 'success' | 'danger' | 'warning'> = { pass: 'success', fail: 'danger', uncertain: 'warning' }
export const CHECK_LABEL: Record<string, string> = { pass: '符合', fail: '不符合', uncertain: '待确认' }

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
  { value: 'submitted', label: '待初审' },
  { value: 'pending_confirm', label: '待确认' },
  { value: 'pending_human', label: '待复核' },
  { value: 'approved', label: '已通过' },
  { value: 'rejected', label: '已驳回' },
  { value: 'pending_materials', label: '待补材料' },
]

export const CATEGORIES: Record<string, string[]> = {
  travel: ['交通费', '住宿费', '市内交通费', '伙食补助'],
  office: ['办公费'],
  entertain: ['业务招待费'],
  meeting: ['会议费'],
  telecom: ['通讯费'],
  taxi: ['交通费'],
}

export const money = (v: number | null | undefined) =>
  v === null || v === undefined ? '' : `¥${v.toLocaleString('zh-CN', { minimumFractionDigits: 2, maximumFractionDigits: 2 })}`

export const pct = (v: number | null | undefined) => (v === null || v === undefined ? '—' : `${(v * 100).toFixed(1)}%`)

export const shortTime = (s: string) => s.replace('T', ' ').slice(0, 16)

export const today = () => {
  const d = new Date()
  return `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`
}
