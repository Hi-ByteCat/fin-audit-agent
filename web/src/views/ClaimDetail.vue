<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, watchJob, type ClaimDetail, type Evidence, type TraceEvent } from '../api'
import AttachmentViewer from '../components/AttachmentViewer.vue'
import TraceTimeline from '../components/TraceTimeline.vue'
import WorksheetPanel from '../components/WorksheetPanel.vue'
import { DECISION_LABEL, DECISION_TYPE, STATUS_TYPE, money, shortTime, tech } from '../utils'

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
const tab = ref('points')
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
      if (ev.type === 'error') ElMessage.error(`审核失败：${ev.message}`)
      await load()
      if (ev.type === 'done') {
        tab.value = 'points'
        live.value = []
      }
    }
  })
}

onMounted(async () => {
  await load()
  if (c.value?.running_job) follow(c.value.running_job)
  else if (route.query.start && c.value?.status === 'submitted' && !c.value.reviews.length) startReview(String(route.query.start))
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
  await ElMessageBox.confirm('把这张单据恢复为“待审核”，以便重新演示（审核记录保留）。', '重置单据', { type: 'warning' })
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

// 人工复核
const human = reactive({ decision: 'approve', comment: '', reviewer: '审核员' })
const humanBusy = ref(false)
const pendingHuman = computed(() => c.value?.status === 'pending_human')
const canComment = computed(() => !!c.value && (pendingHuman.value || (!!review.value && ['approved', 'rejected', 'pending_materials'].includes(c.value.status))))
async function submitHuman() {
  humanBusy.value = true
  try {
    const r = await api.human(props.no, { ...human })
    ElMessage.success(r.changed_status ? '已提交复核结论' : '已记录你的意见（单据状态不变）')
    human.comment = ''
    await load()
    if (r.learn_job) followLearn(r.learn_job)
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    humanBusy.value = false
  }
}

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

// 审核意见卡片上的重点：需要看原票的字段（去重），完整说明默认收起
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
const VERDICT_HINT: Record<string, string> = {
  approve: '各项检查均符合制度',
  reject: '存在不符合制度、不能报销的问题',
  request_materials: '材料不全，补齐后可以重新提交',
  escalate: 'AI 无法确认，需要你看原票后决定',
}
</script>

<template>
  <div class="page" v-loading="loading">
    <template v-if="c">
      <div class="row" style="margin-bottom: 14px">
        <el-button text @click="router.back()">← 返回</el-button>
        <h1 class="page-title" style="margin: 0">{{ c.title }}</h1>
        <el-tag :type="STATUS_TYPE[c.status]">{{ c.status_label }}</el-tag>
        <span class="spacer" />
        <span class="mono muted">{{ c.claim_no }}</span>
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

        <!-- 右：审核 -->
        <div class="right">
          <div class="card">
            <template v-if="c.status === 'submitted' && !running">
              <div class="card-title">这张单据还没有审核</div>
              <div class="row">
                <el-button type="primary" :disabled="!c.reviewable" @click="startReview('agent')">交给 AI 审核</el-button>
                <el-button :disabled="!c.reviewable" @click="startReview('rules')">规则快审</el-button>
                <span class="muted small">规则快审只按制度逐项核对，不调用大模型；遇到看不清的票据会直接转人工</span>
              </div>
            </template>
            <div v-else-if="running" class="row"><b>AI 正在审核…</b><span class="muted small">可以在下方看到每一步</span></div>

            <div v-if="review && !running" class="verdict" :class="`d-${review.decision}`">
              <div class="row">
                <span class="v-label">审核意见</span>
                <el-tag :type="DECISION_TYPE[review.decision]" effect="dark" size="large">{{ DECISION_LABEL[review.decision] }}</el-tag>
                <span class="muted small">{{ VERDICT_HINT[review.decision] }}</span>
                <span class="spacer" />
                <el-select v-if="c.reviews.length > 1" v-model="reviewIdx" size="small" style="width: 150px">
                  <el-option v-for="(r, i) in c.reviews" :key="r.id" :value="i" :label="`第 ${c.reviews.length - i} 次 · ${r.mode_zh}`" />
                </el-select>
              </div>
              <div class="headline">{{ review.headline }}</div>
              <div v-if="lookAt.length" class="look">
                <span class="muted">{{ pendingHuman ? '请重点看原票上的' : '涉及原票上的' }}</span>
                <el-button v-for="(e, k) in lookAt" :key="k" size="small" plain type="primary" @click="locate(e)">{{ e.field_label }}</el-button>
              </div>
              <div class="full-toggle">
                <el-button text size="small" type="info" @click="showFull = !showFull">{{ showFull ? '收起' : '展开' }} AI 的完整说明 {{ showFull ? '▴' : '▾' }}</el-button>
              </div>
              <div v-if="showFull || tech" class="reason">{{ tech ? review.reason : review.reason_zh }}</div>
              <div class="row meta">
                <span class="muted small">{{ review.mode_zh }} · 用时 {{ review.seconds.toFixed(1) }} 秒 · {{ shortTime(review.created_at) }}
                  <template v-if="tech && review.llm_calls"> · 调用大模型 {{ review.llm_calls }} 次，{{ (review.tokens / 1000).toFixed(1) }}k token</template></span>
                <span class="spacer" />
                <el-button v-if="c.status !== 'submitted'" size="small" text @click="resetClaim">重置为待审核</el-button>
              </div>
            </div>
          </div>

          <div v-if="review || running" class="card">
            <el-tabs v-model="tab">
              <el-tab-pane label="审核要点" name="points" :disabled="running">
                <WorksheetPanel v-if="review" :ws="review.worksheet" @locate="locate" />
              </el-tab-pane>
              <el-tab-pane label="AI 审核过程" name="trace">
                <TraceTimeline :events="running ? live : review?.trace || []" :running="running" />
              </el-tab-pane>
              <el-tab-pane label="依据的制度" name="policy" :disabled="running">
                <template v-if="review">
                  <div v-for="(t, k) in review.worksheet.policies" :key="k" class="clause">
                    <el-tag size="small">{{ k }}</el-tag>
                    <div class="clause-text">{{ t }}</div>
                  </div>
                  <el-empty v-if="!Object.keys(review.worksheet.policies).length" :image-size="50" description="规则快审不查找制度原文，各项依据见“审核要点”" />
                </template>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div v-if="canComment" class="card" :class="{ urgent: pendingHuman }">
            <div class="card-title">{{ pendingHuman ? '请你复核' : '复核意见' }}
              <span class="muted" style="font-weight: 400; font-size: 12px">{{ pendingHuman ? '看过原票后给出结论，单据会按你的结论流转' : '对 AI 的结论有不同看法时填写，单据状态不变' }}</span>
            </div>
            <el-form label-width="60px">
              <el-form-item label="结论">
                <el-radio-group v-model="human.decision">
                  <el-radio value="approve">通过</el-radio>
                  <el-radio value="reject">驳回</el-radio>
                  <el-radio value="request_materials">退回补充材料</el-radio>
                </el-radio-group>
              </el-form-item>
              <el-form-item label="说明">
                <el-input v-model="human.comment" type="textarea" :rows="3" maxlength="1000" show-word-limit
                          :placeholder="pendingHuman ? '写明判断依据，例如：乙方未盖章，退回补盖章合同' : '例如：同意驳回 / 应为退回补材料，因为……'" />
              </el-form-item>
              <el-form-item label="复核人">
                <el-input v-model="human.reviewer" style="width: 160px" />
                <span class="spacer" />
                <el-button type="primary" :loading="humanBusy" :disabled="human.comment.trim().length < 2" @click="submitHuman">提交</el-button>
              </el-form-item>
            </el-form>
            <div v-for="(h, i) in c.human_reviews" :key="i" class="hr">
              <el-tag size="small" :type="DECISION_TYPE[h.human_decision]">{{ DECISION_LABEL[h.human_decision] }}</el-tag>
              <span>{{ h.comment }}</span>
              <span class="muted small">— {{ h.reviewer }}，{{ shortTime(h.at) }}<template v-if="h.agent_decision">（AI 意见：{{ DECISION_LABEL[h.agent_decision] }}）</template></span>
            </div>
          </div>

          <div v-if="learnEvents.length || learning" class="card learn">
            <div class="card-title">从这次复核中学习
              <span class="muted" style="font-weight: 400; font-size: 12px">结论被纠正时，系统分析原因，必要时提炼一条经验，经回放验证后才生效</span>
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
              </el-timeline-item>
            </el-timeline>
          </div>
        </div>
      </div>
    </template>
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
.verdict { border-radius: 8px; padding: 12px 14px; background: #f5f7fa; }
.verdict.d-approve { background: #f0f9eb; }
.verdict.d-reject { background: #fef0f0; }
.verdict.d-request_materials { background: #fdf6ec; }
.v-label { font-weight: 600; }
.headline { margin-top: 12px; font-size: 16px; font-weight: 600; line-height: 1.6; color: #1f2d3d; }
.look { display: flex; flex-wrap: wrap; gap: 6px; align-items: center; margin-top: 10px; font-size: 13px; }
.look .el-button { margin-left: 0; }
.full-toggle { margin-top: 6px; margin-left: -8px; }
.reason { margin-top: 4px; padding: 10px 12px; background: rgba(255, 255, 255, 0.7); border-radius: 6px; line-height: 1.8; color: var(--fa-text-2); font-size: 13px; white-space: pre-wrap; }
.meta { margin-top: 8px; }
.clause { margin-bottom: 12px; }
.clause-text { margin-top: 4px; line-height: 1.7; color: var(--fa-text-2); white-space: pre-wrap; }
.urgent { border-color: #f3d19e; box-shadow: 0 0 0 3px rgba(230, 162, 60, 0.12); }
.hr { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; padding: 6px 0; border-top: 1px dashed var(--fa-border); }
@media (max-width: 1200px) {
  .layout { grid-template-columns: 1fr; }
  .att { grid-template-columns: 1fr; }
}
.learn .card-title { display: flex; align-items: baseline; gap: 8px; }
</style>
