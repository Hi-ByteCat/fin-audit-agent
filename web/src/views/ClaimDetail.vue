<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, watchJob, type ClaimDetail, type Evidence, type TraceEvent } from '../api'
import AttachmentViewer from '../components/AttachmentViewer.vue'
import TraceTimeline from '../components/TraceTimeline.vue'
import WorksheetPanel from '../components/WorksheetPanel.vue'
import { DECISION_LABEL, DECISION_TYPE, STATUS_TYPE, SUGGEST_LABEL, firstVisit, money, reviewer, shortTime, tech, tourNonce } from '../utils'

const props = defineProps<{ no: string }>()
const route = useRoute()
const router = useRouter()
const c = ref<ClaimDetail | null>(null)
const loading = ref(true)
const att = ref('')
const hl = ref<string[]>([])
const showAll = ref(false)
const live = ref<TraceEvent[]>([])
const running = ref(false)
const tab = ref('trace')
const reviewIdx = ref(0)
let stop: (() => void) | null = null

async function load() {
  try {
    c.value = await api.claim(props.no)
    if (!att.value && c.value.attachments.length) att.value = c.value.attachments[0].att_no
    reviewIdx.value = 0
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
}

function follow(jobId: string) {
  running.value = true
  live.value = []
  tab.value = 'trace'
  stop = watchJob(jobId, async (ev) => {
    live.value.push(ev)
    if (ev.type === 'done' || ev.type === 'error') {
      running.value = false
      if (ev.type === 'error') ElMessage.error(`初审失败：${ev.message}`)
      await load()
      if (ev.type === 'done') live.value = []
    }
  })
}

onMounted(async () => {
  await load()
  if (c.value?.running_job) follow(c.value.running_job)
  else if (route.query.start && c.value?.status === 'submitted' && !c.value.reviews.length) startReview(String(route.query.start))
  if (c.value?.reviews.length && firstVisit('detail')) tour.value = true
})
onBeforeUnmount(() => stop?.())

async function startReview(mode: string) {
  try {
    const r = await api.review(props.no, mode)
    await load()
    follow(r.job_id)
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}

async function resetClaim() {
  await ElMessageBox.confirm('把这张单据恢复为“待初审”，以便重新演示（初审和复核记录保留）。', '重置单据', { type: 'warning' })
  await api.reset(props.no)
  await load()
}

const current = computed(() => c.value?.attachments.find((a) => a.att_no === att.value))
const review = computed(() => c.value?.reviews[reviewIdx.value])

function locate(e: Evidence) {
  att.value = e.att_no
  hl.value = e.field ? [e.field] : []
  document.querySelector('.att-card')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
}
function pickField(name: string) {
  hl.value = hl.value.includes(name) ? [] : [name]
}

// 审核员下结论：待确认 / 待复核的单据按结论流转；已有结论的单据只记录意见
const toDecide = computed(() => !!c.value && ['pending_confirm', 'pending_human'].includes(c.value.status))
const finalDone = computed(() => !!c.value && !!review.value && ['approved', 'rejected', 'pending_materials'].includes(c.value.status))
const suggestion = computed(() => (c.value?.status === 'pending_human' ? 'escalate' : review.value?.decision))
const dlg = reactive({ open: false, decision: 'approve', comment: '', busy: false, tag: '' as string, learn: true })
// 退回、驳回时按核对中发现的问题起草意见；审核员改过就不再覆盖
// 两句话有 4 个字以上相同的片段，视为说的是同一件事（与后端去重一致）
const overlap = (a: string, b: string) => {
  if (a.length < 4) return b.includes(a)
  for (let k = 0; k + 4 <= a.length; k++) if (b.includes(a.slice(k, k + 4))) return true
  return false
}
const draftText = ref('')
function draftFor(decision: string) {
  if (decision === 'approve') return ''
  const items = (review.value?.worksheet.items || []).filter((i) => i.status === 'fail' || i.status === 'uncertain')
  const seen: string[] = []
  for (const i of [...items].sort((a, b) => Number(a.code.startsWith('LLM_')) - Number(b.code.startsWith('LLM_')))) {
    const t = i.title_zh
    if (!seen.some((k) => overlap(k, t) || overlap(t, k))) seen.push(t)
  }
  if (!seen.length) return ''
  const list = seen.map((t, k) => `${k + 1}. ${t}`).join('\n')
  return decision === 'request_materials' ? `请补充以下材料后重新提交：\n${list}` : `经审核，本单存在以下问题，予以驳回：\n${list}`
}
function setDraft(decision: string) {
  if (dlg.comment && dlg.comment !== draftText.value) return
  draftText.value = draftFor(decision)
  dlg.comment = draftText.value
}
function decide(decision: string) {
  draftText.value = ''
  Object.assign(dlg, { open: true, decision, comment: '', tag: '', learn: true })
  setDraft(decision)
}
watch(() => dlg.decision, setDraft)
// 结论与初审建议不同时，审核员可以直接标注原因，系统据此决定要不要学
const disagrees = computed(() => !!suggestion.value && suggestion.value !== 'escalate' && dlg.decision !== suggestion.value)
const TAGS = [
  { v: 'misread', label: '票据识别有误', tip: '系统看错了票面内容，不需要学' },
  { v: 'written_rule', label: '制度里有规定', tip: '成文制度已有规定，系统没核对到' },
  { v: 'missing_experience', label: '制度没写的规矩', tip: '财务内部一直这样执行，系统会学成一条经验' },
  { v: 'exception', label: '特殊审批', tip: '个案处理，不需要学' },
]
function pickTag(v: string) {
  dlg.tag = dlg.tag === v ? '' : v
  if (dlg.tag === 'misread' || dlg.tag === 'exception') dlg.learn = false
  else if (dlg.tag) dlg.learn = true
}
const agrees = computed(() => c.value?.status === 'pending_confirm' && dlg.decision === suggestion.value)
const dlgHint = computed(() => {
  if (!toDecide.value) return '单据状态不变，你的意见会记录下来；与初审建议不同时，系统会从中学习。'
  if (agrees.value) return '与初审建议一致，可以不写理由。'
  if (suggestion.value === 'escalate') return '请写明判断依据，例如：看过原票，乙方盖章清楚，同意通过。'
  return '你的结论与初审建议不同，请写明理由。系统会分析原因，必要时总结成一条经验，验证后用于以后的初审。'
})
async function submitHuman() {
  dlg.busy = true
  try {
    const r = await api.human(props.no, { decision: dlg.decision, comment: dlg.comment, reviewer: reviewer.value,
      tag: disagrees.value && dlg.tag ? dlg.tag : null, learn: dlg.learn })
    ElMessage.success(r.changed_status ? `已${DECISION_LABEL[dlg.decision]}` : '已记录你的意见（单据状态不变）')
    dlg.open = false
    await load()
    if (r.learn_job) followLearn(r.learn_job)
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    dlg.busy = false
  }
}
const lastHuman = computed(() => c.value?.human_reviews[0])

// 复核之后系统从这次复核中学习：实时显示分析原因、提炼经验、回放验证的过程
const learnEvents = ref<TraceEvent[]>([])
const learning = ref(false)
let stopLearn: (() => void) | undefined
function followLearn(jobId: string) {
  learnEvents.value = []
  learning.value = true
  stopLearn = watchJob(jobId, (ev) => {
    learnEvents.value.push(ev)
    if (ev.type === 'evolve_done' || ev.type === 'error') {
      learning.value = false
      if (ev.type === 'error') ElMessage.error(String(ev.message))
    }
  })
}
onBeforeUnmount(() => stopLearn?.())

// 需要看原票的字段（去重）；初审的完整说明默认收起
const showFull = ref(false)
const lookAt = computed(() => {
  const seen = new Set<string>()
  const out: Evidence[] = []
  for (const i of review.value?.worksheet.items || []) {
    if (i.status === 'pass') continue
    for (const e of i.evidence) {
      const k = `${e.att_no}.${e.field}`
      if (e.field && !seen.has(k)) { seen.add(k); out.push(e) }
    }
  }
  return out.slice(0, 6)
})

const trip = computed(() => c.value?.trip as Record<string, unknown> | null)
const sumLines = computed(() => c.value?.lines.reduce((s, l) => s + l.amount, 0) || 0)
const BTN: Record<string, 'success' | 'warning' | 'danger'> = { approve: 'success', request_materials: 'warning', reject: 'danger' }

// 使用引导
const tour = ref(false)
watch(tourNonce, () => (tour.value = true))
</script>
<template>
  <div class="page" v-loading="loading">
    <template v-if="c">
      <div class="row" style="margin-bottom: 12px">
        <el-button text @click="router.back()">← 返回</el-button>
        <h1 class="page-title" style="margin: 0">{{ c.title }}</h1>
        <el-tag :type="STATUS_TYPE[c.status]">{{ c.status_label }}</el-tag>
        <span class="spacer" />
        <span class="mono muted">{{ c.claim_no }}</span>
      </div>

      <!-- 操作栏：初审建议 + 审核员的处理按钮 -->
      <div id="t-bar" class="card bar" :class="`b-${running ? 'run' : toDecide ? suggestion : finalDone ? 'done' : 'new'}`">
        <template v-if="running">
          <b>正在初审…</b><span class="muted">下方实时显示每一步，通常需要 10–15 秒</span>
        </template>
        <template v-else-if="c.status === 'submitted'">
          <div class="b-main">
            <div class="b-title">这张单据还没有初审</div>
            <div class="muted small">智能初审会逐项核对制度、查验发票，并给出处理建议；规则初审只按制度核对，不调用大模型</div>
          </div>
          <el-button type="primary" :disabled="!c.reviewable" @click="startReview('agent')">开始智能初审</el-button>
          <el-button :disabled="!c.reviewable" @click="startReview('rules')">规则初审</el-button>
        </template>
        <template v-else-if="toDecide && review">
          <div class="b-main">
            <div class="row" style="gap: 8px">
              <span class="b-label">初审建议</span>
              <el-tag :type="suggestion === 'escalate' ? 'warning' : DECISION_TYPE[suggestion!]" effect="dark">{{ SUGGEST_LABEL[suggestion!] }}</el-tag>
              <span class="muted small">{{ review.mode_zh }} · {{ shortTime(review.created_at) }}</span>
            </div>
            <div class="b-title">{{ review.headline }}</div>
          </div>
          <div id="t-actions" class="b-actions">
            <span class="muted small">你的结论：</span>
            <el-button v-for="k in ['approve', 'request_materials', 'reject']" :key="k" :type="BTN[k]"
                       :plain="k !== suggestion" @click="decide(k)">{{ DECISION_LABEL[k] }}</el-button>
          </div>
        </template>
        <template v-else-if="review">
          <div class="b-main">
            <div class="row" style="gap: 8px">
              <span class="b-label">结论</span>
              <el-tag :type="STATUS_TYPE[c.status]" effect="dark">{{ c.status_label }}</el-tag>
              <span v-if="lastHuman" class="muted small">由 {{ lastHuman.reviewer }} 确认 · {{ shortTime(lastHuman.at) }}
                <template v-if="lastHuman.agent_decision && lastHuman.agent_decision !== lastHuman.human_decision">（初审建议为“{{ DECISION_LABEL[lastHuman.agent_decision] }}”）</template>
              </span>
            </div>
            <div class="b-title">{{ lastHuman && lastHuman.comment !== '同意初审建议' ? lastHuman.comment : review.headline }}</div>
          </div>
          <el-button size="small" @click="decide(c.status === 'approved' ? 'reject' : 'approve')">补充意见</el-button>
          <el-dropdown trigger="click" @command="resetClaim">
            <el-button size="small" text>更多 ▾</el-button>
            <template #dropdown><el-dropdown-menu><el-dropdown-item command="reset">恢复为待初审（演示用）</el-dropdown-item></el-dropdown-menu></template>
          </el-dropdown>
        </template>
      </div>

      <div class="layout">
        <!-- 左：报销单与票据 -->
        <div class="left">
          <div class="card">
            <dl class="kv">
              <dt>报销类型</dt><dd>{{ c.subtype_label }}</dd>
              <dt>报销人</dt><dd>{{ c.employee.name }}（{{ c.employee.emp_no }}）· {{ c.employee.department }} · {{ c.employee.title }} · {{ c.employee.grade }} 级 · 常驻{{ c.employee.base_city }}</dd>
              <dt>报销金额</dt><dd><b class="num">{{ money(c.total) }}</b><span class="muted"> · {{ c.submit_date }} 提交</span></dd>
              <template v-if="trip">
                <dt>出差</dt><dd>{{ c.employee.base_city }} → {{ trip.destination }}，{{ trip.start }} 至 {{ trip.end }}<span v-if="trip.purpose" class="muted"> · {{ trip.purpose }}</span></dd>
              </template>
              <template v-if="c.contract">
                <dt>合同</dt><dd>{{ c.contract.contract_no }} · {{ c.contract.supplier }} · 合同总额 {{ money(c.contract.total) }}<span class="muted"> · 本次付{{ c.payment_stage }}</span></dd>
              </template>
            </dl>
            <el-table :data="c.lines" size="small" style="margin-top: 12px" :show-summary="true"
                      :summary-method="() => ['合计', '', '', money(sumLines), '']">
              <el-table-column prop="category" label="费用项目" width="110" />
              <el-table-column prop="description" label="说明" min-width="160" show-overflow-tooltip />
              <el-table-column prop="date" label="日期" width="105" />
              <el-table-column label="金额" width="110" align="right"><template #default="{ row }"><span class="num">{{ money(row.amount) }}</span></template></el-table-column>
              <el-table-column label="票据" width="90">
                <template #default="{ row }"><el-link v-if="row.attachment_no" type="primary" @click="locate({ att_no: row.attachment_no })">查看</el-link></template>
              </el-table-column>
            </el-table>
          </div>

          <div class="card att-card">
            <div class="row" style="margin-bottom: 10px">
              <el-radio-group v-model="att" size="small" @change="hl = []">
                <el-radio-button v-for="a in c.attachments" :key="a.att_no" :value="a.att_no">{{ a.kind_label }}</el-radio-button>
              </el-radio-group>
              <span class="spacer" />
              <el-switch v-model="showAll" size="small" active-text="在图上标出识别内容" />
            </div>
            <div v-if="current" class="att">
              <AttachmentViewer :att="current" :highlight="hl" :show-all="showAll" @pick="pickField" />
              <div class="fields">
                <div class="muted small" style="margin-bottom: 6px">识别出的内容（点击在图上定位）</div>
                <div v-for="f in current.fields" :key="f.name" class="field clickable" :class="{ on: hl.includes(f.name) }" @click="pickField(f.name)">
                  <span class="muted">{{ f.label }}</span>
                  <span class="val">{{ f.value }}</span>
                  <el-tag v-if="f.conf === 'low' || f.conf === 'missing'" size="small" type="warning" effect="plain">看不清</el-tag>
                  <el-tag v-else-if="f.conf === 'corrected'" size="small" type="success" effect="plain">已核实更正</el-tag>
                  <el-tag v-else-if="tech && f.conf !== 'high'" size="small" type="info" effect="plain">{{ f.conf_zh }}</el-tag>
                </div>
                <div v-if="!current.parsed" class="muted">这张附件还没有识别</div>
                <el-alert v-else-if="!current.fields.length" type="warning" :closable="false" show-icon
                          title="这张附件没有识别出内容（可能拍得不清楚），请直接看原图判断" />
              </div>
            </div>
          </div>
        </div>

        <!-- 右：核对结果 -->
        <div class="right">
          <div v-if="!review && !running" class="card placeholder">
            <div class="card-title">初审后会看到什么</div>
            <div class="ph-row"><span class="dot" />材料与审批手续<span class="muted">审批单、水单、签到表等附件是否齐全，审批人有没有权限</span></div>
            <div class="ph-row"><span class="dot" />票据真实有效<span class="muted">抬头、查验结果、开票日期、实名是否对得上</span></div>
            <div class="ph-row"><span class="dot" />费用标准与预算<span class="muted">住宿、交通、招待是否超标，预算是否够用</span></div>
            <div class="ph-row"><span class="dot" />重复与其他风险<span class="muted">是否重复报销，以及审核员教给系统的经验</span></div>
            <div class="muted small" style="margin-top: 10px">每组一个状态灯：绿色符合，黄色待确认，红色不符合。点“看原票”会在左边的票据图上标出位置。</div>
          </div>
          <div v-if="review && !running" id="t-checks" class="card">
            <div class="card-title">核对结果
              <span class="spacer" />
              <el-select v-if="c.reviews.length > 1" v-model="reviewIdx" size="small" style="width: 160px">
                <el-option v-for="(r, i) in c.reviews" :key="r.id" :value="i" :label="`第 ${c.reviews.length - i} 次 · ${r.mode_zh}`" />
              </el-select>
            </div>
            <div v-if="lookAt.length" class="look">
              <span class="muted">{{ toDecide ? '请重点看原票上的' : '涉及原票上的' }}</span>
              <el-button v-for="(e, k) in lookAt" :key="k" size="small" plain type="primary" @click="locate(e)">{{ e.field_label }}</el-button>
            </div>
            <WorksheetPanel :key="review.id" :ws="review.worksheet" @locate="locate" />
            <div class="full">
              <el-button text size="small" type="info" @click="showFull = !showFull">{{ showFull ? '收起' : '查看' }}初审的完整说明 {{ showFull ? '▴' : '▾' }}</el-button>
              <span class="spacer" />
              <span class="muted small">{{ review.mode_zh }} · 用时 {{ review.seconds.toFixed(1) }} 秒
                <template v-if="tech && review.llm_calls"> · 调用大模型 {{ review.llm_calls }} 次，{{ (review.tokens / 1000).toFixed(1) }}k token</template></span>
            </div>
            <div v-if="showFull || tech" class="reason">{{ tech ? review.reason : review.reason_zh }}</div>
          </div>

          <div v-if="review || running" class="card">
            <el-tabs v-model="tab">
              <el-tab-pane label="初审过程" name="trace">
                <TraceTimeline :events="running ? live : review?.trace || []" :running="running" running-text="正在初审…" />
              </el-tab-pane>
              <el-tab-pane label="依据的制度" name="policy" :disabled="running">
                <template v-if="review">
                  <div v-for="(t, k) in review.worksheet.policies" :key="k" class="clause">
                    <el-tag size="small">{{ k }}</el-tag>
                    <div class="clause-text">{{ t }}</div>
                  </div>
                  <el-empty v-if="!Object.keys(review.worksheet.policies).length" :image-size="50" description="规则初审不查找制度原文，各项依据见“核对结果”" />
                </template>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div v-if="learnEvents.length || learning" class="card learn">
            <div class="card-title">从这次复核中学习
              <span class="muted" style="font-weight: 400; font-size: 12px">结论与初审建议不同时，系统分析原因，必要时总结一条经验，验证后才生效</span>
              <span class="spacer" />
              <router-link to="/experiences" class="small">去经验库看看 →</router-link>
            </div>
            <TraceTimeline :events="learnEvents" :running="learning" running-text="正在学习…" />
          </div>

          <div v-if="c.audit_logs.length" class="card">
            <div class="card-title">处理记录</div>
            <el-timeline>
              <el-timeline-item v-for="(l, i) in c.audit_logs" :key="i" :timestamp="shortTime(l.at)" placement="top" size="small">
                <span>{{ l.from_label }} → <b>{{ l.to_label }}</b></span>
                <span class="muted small"> · {{ l.actor_zh }}</span>
                <div v-if="l.actor_type === 'human' && l.reason" class="muted small">{{ l.reason }}</div>
              </el-timeline-item>
            </el-timeline>
            <div v-for="(h, i) in c.human_reviews.filter((x) => !x.changed_status)" :key="i" class="hr">
              <el-tag size="small" :type="DECISION_TYPE[h.human_decision]">{{ DECISION_LABEL[h.human_decision] }}</el-tag>
              <span>{{ h.comment }}</span>
              <span class="muted small">— {{ h.reviewer }} 的补充意见，{{ shortTime(h.at) }}</span>
            </div>
          </div>
        </div>
      </div>
    </template>

    <el-dialog v-model="dlg.open" :title="toDecide ? '确认结论' : '补充意见'" width="520px" append-to-body>
      <el-form label-width="64px">
        <el-form-item label="结论">
          <el-radio-group v-model="dlg.decision">
            <el-radio v-for="k in ['approve', 'request_materials', 'reject']" :key="k" :value="k">
              {{ DECISION_LABEL[k] }}<span v-if="toDecide && k === suggestion" class="muted">（建议）</span>
            </el-radio>
          </el-radio-group>
        </el-form-item>
        <el-form-item label="理由">
          <el-input v-model="dlg.comment" type="textarea" :rows="dlg.comment.includes('\n') ? 5 : 3" maxlength="1000"
                    :placeholder="agrees ? '选填' : '例如：酒店和出差目的地不在一个城市，驳回'" />
          <div class="muted small dlg-hint">{{ dlg.comment && dlg.comment === draftText ? '已按发现的问题起草，可以直接修改。' : '' }}{{ dlgHint }}</div>
        </el-form-item>
        <el-form-item v-if="disagrees" label="原因">
          <div class="tags">
            <el-tooltip v-for="t in TAGS" :key="t.v" :content="t.tip" placement="top">
              <el-check-tag :checked="dlg.tag === t.v" @change="pickTag(t.v)">{{ t.label }}</el-check-tag>
            </el-tooltip>
          </div>
          <el-checkbox v-model="dlg.learn" class="learn">交给系统学习（分析原因，必要时总结成经验，验证后用于以后的初审）</el-checkbox>
        </el-form-item>
        <el-form-item label="复核人"><el-input v-model="reviewer" style="width: 160px" /></el-form-item>
      </el-form>
      <template #footer>
        <el-button @click="dlg.open = false">取消</el-button>
        <el-button :type="BTN[dlg.decision]" :loading="dlg.busy" :disabled="!agrees && dlg.comment.trim().length < 2" @click="submitHuman">
          确认{{ DECISION_LABEL[dlg.decision] }}
        </el-button>
      </template>
    </el-dialog>

    <el-tour v-model="tour" :z-index="3000">
      <el-tour-step target="#t-bar" title="初审建议和你的结论" description="上面一句话说明初审发现了什么。确认无误就点对应的按钮；和建议不同时写上理由，系统会从中学习。" placement="bottom" />
      <el-tour-step target="#t-checks" title="核对结果" description="分成四组，红灯是不符合，黄灯是待确认。点开看具体哪一项、依据哪条制度。" placement="left" />
      <el-tour-step target=".att-card" title="看原票" description="点“看原票”或上方的字段按钮，会切换到对应票据并在图上标出位置。" placement="right" />
    </el-tour>
  </div>
</template>

<style scoped>
.layout { display: grid; grid-template-columns: minmax(0, 1.15fr) minmax(0, 1fr); gap: 16px; align-items: start; }
.left .card + .card, .right .card + .card { margin-top: 16px; }
.att-card { scroll-margin-top: 70px; }
.small { font-size: 12px; }
.att { display: grid; grid-template-columns: minmax(0, 1fr) 250px; gap: 14px; align-items: start; }
.fields { max-height: 760px; overflow: auto; font-size: 13px; }
.field { display: flex; gap: 6px; align-items: baseline; flex-wrap: wrap; padding: 5px 8px; border-radius: 4px; }
.field:hover { background: #f5f7fa; }
.field.on { background: #fef0f0; }
.field .val { font-weight: 500; word-break: break-all; }
.bar { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; position: sticky; top: 64px; z-index: 5;
  box-shadow: 0 2px 10px rgba(31, 45, 61, 0.06); border-left: 4px solid #909399; }
.b-approve { border-left-color: #67c23a; }
.b-reject { border-left-color: #f56c6c; }
.b-request_materials, .b-escalate { border-left-color: #e6a23c; }
.b-new, .b-run { border-left-color: #409eff; }
.b-main { flex: 1; min-width: 0; }
.b-label { font-weight: 600; }
.b-title { margin-top: 6px; font-size: 16px; font-weight: 600; color: #1f2d3d; line-height: 1.5; }
.b-actions { display: flex; align-items: center; gap: 8px; }
.b-actions .el-button { margin-left: 0; }
.placeholder .ph-row { display: flex; align-items: baseline; gap: 10px; padding: 8px 0; border-top: 1px dashed var(--fa-border); font-weight: 500; }
.placeholder .ph-row .muted { font-weight: 400; font-size: 13px; }
.placeholder .dot { flex: none; width: 9px; height: 9px; border-radius: 50%; background: #c0c4cc; align-self: center; }
.dlg-hint { line-height: 1.6; margin-top: 6px; }
.tags { display: flex; gap: 8px; flex-wrap: wrap; }
.learn { margin-top: 6px; }
.learn :deep(.el-checkbox__label) { font-size: 12px; color: var(--fa-text-2); white-space: normal; line-height: 1.5; }
.full { display: flex; align-items: center; margin-top: 4px; margin-left: -8px; }
.look { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-bottom: 12px; font-size: 13px; }
.look .el-button { margin-left: 0; }
.reason { margin-top: 4px; padding: 10px 12px; background: #f7f8fa; border-radius: 6px; line-height: 1.8; color: var(--fa-text-2); font-size: 13px; white-space: pre-wrap; }
.meta { margin-top: 8px; }
.clause { margin-bottom: 12px; }
.clause-text { margin-top: 4px; line-height: 1.7; color: var(--fa-text-2); white-space: pre-wrap; }
.hr { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; padding: 6px 0; border-top: 1px dashed var(--fa-border); }
@media (max-width: 1200px) {
  .layout { grid-template-columns: 1fr; }
  .att { grid-template-columns: 1fr; }
}
.learn .card-title { display: flex; align-items: baseline; gap: 8px; }
</style>
