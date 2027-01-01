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
  uploaded: boolean
  running: boolean
  last_decision: string | null
  last_mode: string | null
  last_reason: string | null
  risk: string | null
}

export interface FieldInfo {
  name: string
  label: string
  value: string
  bbox: number[] | null
  conf: string
  conf_zh: string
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
  method?: string
  seconds?: number
}

export interface Evidence {
  att_no: string
  field?: string
  field_label?: string | null
  value?: string | null
  bbox?: number[] | null
  conf?: string
  conf_zh?: string
}

export interface CheckItem {
  code: string
  title: string
  title_zh: string
  ref: string
  action: string
  status: string
  status_zh: string
  detail: string
  detail_zh: string
  evidence: Evidence[]
  source: string
  highlight?: boolean
  group: string
}

export interface Worksheet {
  claim_no: string
  subtype: string
  items: CheckItem[]
  notes: string[]
  notes_zh: string[]
  policies: Record<string, string>
}

export interface Narration {
  kind: string // stage / info / tool / fix / warn / blocked / decision / say / done / error
  title: string
  text: string
}

export interface TraceEvent {
  type: string // stage / tool / text / done / error
  name?: string
  label?: string
  args?: Record<string, unknown>
  result?: Record<string, unknown>
  content?: string
  zh?: Narration
  [k: string]: unknown
}

export interface ReviewInfo {
  id: number
  mode: string
  mode_zh: string
  decision: string
  decision_label: string
  reason: string
  reason_zh: string
  headline: string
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
  audit_logs: { from: string; to: string; from_label: string; to_label: string; actor: string; actor_zh: string; actor_type: string; reason: string; at: string }[]
  human_reviews: { agent_decision: string | null; human_decision: string; comment: string; reviewer: string; changed_status: boolean; at: string }[]
  running_job: string | null
}

export interface QuickCheck {
  title: string
  status: string
  detail: string
  suggest?: string
}

export interface Experience {
  code: string; version: number; status: string; status_zh: string; title: string; condition: string; action: string
  action_zh: string; subtypes: string[]; subtypes_zh: string[]; check: string | null; applied: number; helped: number; hurt: number
  source_cases: { claim_no: string; title: string }[]; replay: Record<string, unknown>
  history: { version?: number; why: string; check?: string | null }[]; created_at: string; updated_at: string
}
export interface EvolutionOverview {
  version: number; cases: number; history_cases: number; corrections: number; experiences: Experience[]
  versions: { version: number; note: string; active: number; processed: number; codes: string[]; at: string }[]
  events: { claim_no: string; history: boolean; system: string; final: string; comment: string; fired: string[]
    attribution: string | null; attribution_zh: string; outcome: string; at: string }[]
  learning: string[]
}
export interface EvolveRun {
  tag: string; label: string; desc: string; mode: string; stream: number; stream_errors: number; noisy: number | null
  experiences: Record<string, number>; llm_calls: number | null; tokens: number
  points: { x: number; active: number | null; test?: Record<string, any>; hidden_test?: Record<string, any> }[]
}
export interface Employee { emp_no: string; name: string; department: string; title: string; grade: number; base_city: string }

export interface Line { category: string; description: string; amount: number | null; date: string | null; days?: number | null; attachment_no?: string | null }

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

const post = <T>(url: string, body?: unknown) => request<T>(url, { method: 'POST', body: body === undefined ? undefined : JSON.stringify(body) })
const enc = encodeURIComponent

export const api = {
  health: () => request<{ ok: boolean; llm: boolean; agents_ready: boolean; vlm: boolean }>('/api/health'),
  home: () => request<Record<string, any>>('/api/home'),
  ops: () => request<Record<string, any>>('/api/ops'),
  departments: () => request<string[]>('/api/departments'),
  uploadInfo: (no: string) => request<AttachmentInfo>(`/api/uploads/${enc(no)}`),
  metrics: () => request<{ evals: Record<string, any>[]; evolution: EvolveRun[] }>('/api/metrics'),
  evolution: () => request<EvolutionOverview>('/api/evolution'),
  expStatus: (code: string, status: string) => post<{ ok: boolean }>(`/api/evolution/experiences/${enc(code)}/status`, { status }),
  rollback: (v: number) => post<{ ok: boolean }>(`/api/evolution/rollback/${v}`),
  preset: (kind: string) => post<{ ok: boolean }>(`/api/evolution/preset/${enc(kind)}`),
  claims: (params: Record<string, string | number | boolean | undefined>) => {
    const q = new URLSearchParams()
    for (const [k, v] of Object.entries(params)) if (v !== undefined && v !== '') q.set(k, String(v))
    return request<{ total: number; items: ClaimRow[] }>(`/api/claims?${q}`)
  },
  claim: (no: string) => request<ClaimDetail>(`/api/claims/${enc(no)}`),
  review: (no: string, mode: string) => post<{ job_id: string }>(`/api/claims/${enc(no)}/review`, { mode }),
  reviewQueue: (mode: string, n: number) => post<{ jobs: Record<string, string> }>('/api/review-queue', { mode, n }),
  confirm: (claim_nos: string[], reviewer: string) => post<{ ok: boolean; confirmed: string[] }>('/api/claims/confirm', { claim_nos, reviewer }),
  human: (no: string, body: { decision: string; comment: string; reviewer: string; tag?: string | null; learn?: boolean }) =>
    post<{ ok: boolean; changed_status: boolean; status: string; learn_job: string | null }>(`/api/claims/${enc(no)}/human`, body),
  reset: (no: string) => post<{ ok: boolean }>(`/api/claims/${enc(no)}/reset`),
  resetAll: () => post<{ ok: boolean }>('/api/admin/reset'),
  upload: async (file: File) => {
    const r = await fetch('/api/uploads', { method: 'POST', body: file, headers: { 'Content-Type': file.type || 'application/octet-stream' } })
    if (!r.ok) {
      let msg = `${r.status}`
      try { msg = (await r.json()).detail || msg } catch { /* 不是 JSON */ }
      throw new Error(msg)
    }
    return (await r.json()) as AttachmentInfo
  },
  quickcheck: (no: string, date: string) =>
    post<{ checks: QuickCheck[]; is_invoice: boolean; date: string }>(`/api/quickcheck/${enc(no)}?date=${enc(date)}`),
  samples: () => request<{ quick: { key: string; title: string; desc: string; date: string }[]; claims: { key: string; title: string; count: number }[] }>('/api/samples'),
  sampleQuick: (key: string) => post<AttachmentInfo>(`/api/samples/quick/${enc(key)}`),
  sampleClaim: (key: string) => request<{ emp_no: string; subtype: string; title: string; submit_date: string; trip: Record<string, string> | null; attachments: string[]; allowance: Line[] }>(`/api/samples/claims/${enc(key)}`),
  sampleAttachment: (att: string) => post<AttachmentInfo>(`/api/samples/attachment/${enc(att)}`),
  employees: (q: string) => request<Employee[]>(`/api/employees?q=${enc(q)}`),
  suggestLine: (no: string, subtype: string) => post<{ line: Line | null }>(`/api/suggest-line/${enc(no)}?subtype=${enc(subtype)}`),
  createClaim: (body: Record<string, unknown>) => post<{ claim_no: string }>('/api/claims', body),
}

/** 订阅审核进度（SSE）。返回关闭函数。 */
export function watchJob(jobId: string, onEvent: (e: TraceEvent) => void): () => void {
  const es = new EventSource(`/api/jobs/${jobId}/events`)
  es.onmessage = (m) => {
    const ev = JSON.parse(m.data) as TraceEvent
    onEvent(ev)
    if (ev.type === 'done' || ev.type === 'error' || ev.type === 'evolve_done') es.close()
  }
  es.onerror = () => es.close()
  return () => es.close()
}
