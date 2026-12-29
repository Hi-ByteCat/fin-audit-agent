// 后端接口与数据类型
export interface ClaimRow {
  claim_no: string
  subtype: string
  subtype_label: string
  title: string
  employee: string
  department: string
  total: number
  submit_date: string
  status: string
  status_label: string
  attachments: number
  reviewable: boolean
  last_decision: string | null
  last_mode: string | null
}

export interface FieldInfo {
  name: string
  label: string
  value: string
  bbox: number[] | null
  conf: string
}

export interface AttachmentInfo {
  att_no: string
  url: string
  width: number
  height: number
  parsed: boolean
  kind: string | null
  kind_label: string
  fields: FieldInfo[]
}

export interface Evidence {
  att_no: string
  field?: string
  value?: string | null
  bbox?: number[] | null
  conf?: string
}

export interface CheckItem {
  code: string
  title: string
  ref: string
  action: string
  status: string
  detail: string
  evidence: Evidence[]
  source: string
  highlight?: boolean
}

export interface Worksheet {
  claim_no: string
  subtype: string
  items: CheckItem[]
  notes: string[]
  policies: Record<string, string>
}

export interface TraceEvent {
  type: string // stage / tool / text / done / error
  name?: string
  label?: string
  args?: Record<string, unknown>
  result?: Record<string, unknown>
  content?: string
  [k: string]: unknown
}

export interface ReviewInfo {
  id: number
  mode: string
  decision: string
  decision_label: string
  reason: string
  worksheet: Worksheet
  trace: TraceEvent[]
  seconds: number
  llm_calls: number
  tokens: number
  created_at: string
}

export interface ClaimDetail {
  claim_no: string
  subtype: string
  subtype_label: string
  title: string
  submit_date: string
  total: number
  budget_subject: string
  status: string
  status_label: string
  trip: Record<string, string> | null
  payment_stage: string | null
  reviewable: boolean
  employee: { name: string; emp_no: string; grade: number; title: string; department: string; base_city: string }
  lines: { category: string; description: string; amount: number; date: string | null; days: number | null; attachment_no: string | null }[]
  contract?: {
    contract_no: string; title: string; supplier: string; supplier_tax_id: string; total: number; signed_date: string
    payment_terms: { stage: string; ratio: number; condition: string }[]
    payments: { stage: string; amount: number; date: string }[]
  }
  attachments: AttachmentInfo[]
  reviews: ReviewInfo[]
  audit_logs: { from: string; to: string; from_label: string; to_label: string; actor: string; actor_type: string; reason: string; at: string }[]
  human_reviews: { agent_decision: string | null; human_decision: string; comment: string; reviewer: string; changed_status: boolean; at: string }[]
  running_job: string | null
}

async function request<T>(url: string, init?: RequestInit): Promise<T> {
  const r = await fetch(url, { headers: { 'Content-Type': 'application/json' }, ...init })
  if (!r.ok) {
    let msg = `${r.status} ${r.statusText}`
    try {
      const body = await r.json()
      if (typeof body.detail === 'string') msg = body.detail
      else if (Array.isArray(body.detail)) msg = body.detail.map((d: { msg: string }) => d.msg).join('；')
    } catch { /* 不是 JSON */ }
    throw new Error(msg)
  }
  return r.json() as Promise<T>
}

export const api = {
  health: () => request<{ ok: boolean; llm: boolean; agents_ready: boolean }>('/api/health'),
  overview: () => request<Record<string, any>>('/api/overview'),
  claims: (params: Record<string, string | number | boolean | undefined>) => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') q.set(k, String(v))
    return request<{ total: number; items: ClaimRow[] }>(`/api/claims?${q}`)
  },
  claim: (no: string) => request<ClaimDetail>(`/api/claims/${encodeURIComponent(no)}`),
  review: (no: string, mode: string) =>
    request<{ job_id: string }>(`/api/claims/${encodeURIComponent(no)}/review`, { method: 'POST', body: JSON.stringify({ mode }) }),
  human: (no: string, body: { decision: string; comment: string; reviewer: string }) =>
    request<{ ok: boolean; changed_status: boolean; status: string }>(`/api/claims/${encodeURIComponent(no)}/human`, {
      method: 'POST', body: JSON.stringify(body),
    }),
  reset: (no: string) => request<{ ok: boolean }>(`/api/claims/${encodeURIComponent(no)}/reset`, { method: 'POST' }),
  resetAll: () => request<{ ok: boolean }>('/api/admin/reset', { method: 'POST' }),
}

/** 订阅审核进度（SSE）。返回关闭函数。 */
export function watchJob(jobId: string, onEvent: (e: TraceEvent) => void): () => void {
  const es = new EventSource(`/api/jobs/${jobId}/events`)
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data) as TraceEvent
    onEvent(ev)
    if (ev.type === 'done' || ev.type === 'error') es.close()
  }
  es.onerror = () => es.close()
  return () => es.close()
}
