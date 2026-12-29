<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api, watchJob, type ClaimDetail, type Evidence, type TraceEvent } from '../api'
import AttachmentViewer from '../components/AttachmentViewer.vue'
import TraceTimeline from '../components/TraceTimeline.vue'
import WorksheetPanel from '../components/WorksheetPanel.vue'
import { CONF_LABEL, DECISION_LABEL, DECISION_TYPE, MODE_LABEL, STATUS_TYPE, money, shortTime } from '../utils'

const props = defineProps<{ no: string }>()
const router = useRouter()
const c = ref<ClaimDetail | null>(null)
const loading = ref(true)
const att = ref('')
const hl = ref<string[]>([])
const showAll = ref(true)
const mode = ref('agent')
const live = ref<TraceEvent[]>([])
const running = ref(false)
const tab = ref('worksheet')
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
        tab.value = 'worksheet'
        live.value = []
      }
    }
  })
}

onMounted(async () => {
  await load()
  if (c.value?.running_job) follow(c.value.running_job)
})
onBeforeUnmount(() => stop?.())

async function startReview() {
  try {
    const r = await api.review(props.no, mode.value)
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

function fieldLabel(attNo: string, field: string) {
  return c.value?.attachments.find((a) => a.att_no === attNo)?.fields.find((f) => f.name === field)?.label || field
}

function locate(e: Evidence) {
  att.value = e.att_no
  hl.value = e.field ? [e.field] : []
  document.querySelector('.left')?.scrollIntoView({ behavior: 'smooth', block: 'start' })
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
    ElMessage.success(r.changed_status ? '已提交人工结论' : '已记录复核意见（不改变单据状态）')
    human.comment = ''
    await load()
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    humanBusy.value = false
  }
}

const trip = computed(() => c.value?.trip as Record<string, unknown> | null)
const sumLines = computed(() => c.value?.lines.reduce((s, l) => s + l.amount, 0) || 0)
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
        <!-- 左：单据与附件 -->
        <div class="left">
          <div class="card">
            <dl class="kv">
              <dt>类型</dt><dd>{{ c.subtype_label }}<span class="muted"> · {{ c.budget_subject }}</span></dd>
              <dt>报销人</dt><dd>{{ c.employee.name }}（{{ c.employee.emp_no }}）· {{ c.employee.department }} · {{ c.employee.title }} · {{ c.employee.grade }} 级 · 常驻{{ c.employee.base_city }}</dd>
              <dt>金额</dt><dd><b class="num">{{ money(c.total) }}</b><span class="muted"> · 提交于 {{ c.submit_date }}</span></dd>
              <template v-if="trip">
                <dt>出差</dt><dd>{{ c.employee.base_city }} → {{ trip.destination }}，{{ trip.start }} 至 {{ trip.end }}<span class="muted"> · {{ trip.purpose }}</span></dd>
              </template>
              <template v-if="c.contract">
                <dt>合同</dt><dd>{{ c.contract.contract_no }} · {{ c.contract.supplier }} · 总额 {{ money(c.contract.total) }}<span class="muted"> · 本次{{ c.payment_stage }}</span></dd>
              </template>
            </dl>
            <el-table :data="c.lines" size="small" style="margin-top: 12px" :show-summary="true"
                      :summary-method="() => ['合计', '', '', money(sumLines), '']">
              <el-table-column prop="category" label="费用项目" width="120" />
              <el-table-column prop="description" label="说明" min-width="160" show-overflow-tooltip />
              <el-table-column prop="date" label="日期" width="105" />
              <el-table-column label="金额" width="110" align="right"><template #default="{ row }"><span class="num">{{ money(row.amount) }}</span></template></el-table-column>
              <el-table-column label="附件" width="110">
                <template #default="{ row }"><el-link v-if="row.attachment_no" type="primary" @click="locate({ att_no: row.attachment_no })">{{ row.attachment_no }}</el-link></template>
              </el-table-column>
            </el-table>
          </div>

          <div class="card">
            <div class="row" style="margin-bottom: 10px">
              <el-radio-group v-model="att" size="small" @change="hl = []">
                <el-radio-button v-for="a in c.attachments" :key="a.att_no" :value="a.att_no">{{ a.kind_label }}</el-radio-button>
              </el-radio-group>
              <span class="spacer" />
              <el-switch v-model="showAll" size="small" active-text="显示全部识别框" />
            </div>
            <div v-if="current" class="att">
              <AttachmentViewer :att="current" :highlight="hl" :show-all="showAll" @pick="pickField" />
              <div class="fields">
                <div class="muted small" style="margin-bottom: 6px">{{ current.att_no }} · 识别字段（点击定位）</div>
                <div v-for="f in current.fields" :key="f.name" class="field clickable" :class="{ on: hl.includes(f.name) }" @click="pickField(f.name)">
                  <span class="muted">{{ f.label }}</span>
                  <span class="val">{{ f.value }}</span>
                  <el-tag v-if="f.conf !== 'high'" size="small" :type="f.conf === 'low' || f.conf === 'missing' ? 'warning' : f.conf === 'corrected' ? 'success' : 'info'" effect="plain">{{ CONF_LABEL[f.conf] || f.conf }}</el-tag>
                </div>
                <div v-if="!current.parsed" class="muted">附件尚未解析</div>
              </div>
            </div>
          </div>
        </div>

        <!-- 右：审核 -->
        <div class="right">
          <div class="card">
            <div class="row">
              <template v-if="c.status === 'submitted'">
                <el-radio-group v-model="mode" size="small" :disabled="running">
                  <el-radio-button value="agent">Agent 审核</el-radio-button>
                  <el-radio-button value="rules">仅规则</el-radio-button>
                </el-radio-group>
                <el-button type="primary" :loading="running" :disabled="!c.reviewable" @click="startReview">{{ running ? '审核中' : '开始审核' }}</el-button>
              </template>
              <span v-else-if="running" class="muted">审核中…</span>
              <span class="spacer" />
              <el-button v-if="c.status !== 'submitted' && !running" size="small" @click="resetClaim">重置为待审核</el-button>
            </div>

            <div v-if="review && !running" class="verdict" :class="`d-${review.decision}`">
              <div class="row">
                <el-tag :type="DECISION_TYPE[review.decision]" effect="dark" size="large">{{ DECISION_LABEL[review.decision] }}</el-tag>
                <span class="muted small">{{ MODE_LABEL[review.mode] }} · {{ review.seconds.toFixed(1) }} 秒
                  <template v-if="review.llm_calls"> · 大模型 {{ review.llm_calls }} 次 / {{ (review.tokens / 1000).toFixed(1) }}k token</template>
                  · {{ shortTime(review.created_at) }}</span>
                <span class="spacer" />
                <el-select v-if="c.reviews.length > 1" v-model="reviewIdx" size="small" style="width: 150px">
                  <el-option v-for="(r, i) in c.reviews" :key="r.id" :value="i" :label="`第 ${c.reviews.length - i} 次 · ${MODE_LABEL[r.mode]}`" />
                </el-select>
              </div>
              <div class="reason">{{ review.reason }}</div>
            </div>
            <el-empty v-else-if="!running" :image-size="60" description="还没有审核记录" />
          </div>

          <div v-if="review || running" class="card">
            <el-tabs v-model="tab">
              <el-tab-pane label="工作底稿" name="worksheet" :disabled="running">
                <WorksheetPanel v-if="review" :ws="review.worksheet" :field-label="fieldLabel" @locate="locate" />
              </el-tab-pane>
              <el-tab-pane label="审核过程" name="trace">
                <TraceTimeline :events="running ? live : review?.trace || []" :running="running" />
              </el-tab-pane>
              <el-tab-pane label="制度条款" name="policy" :disabled="running">
                <template v-if="review">
                  <div v-for="(t, k) in review.worksheet.policies" :key="k" class="clause">
                    <el-tag size="small">{{ k }}</el-tag>
                    <div class="clause-text">{{ t }}</div>
                  </div>
                  <el-empty v-if="!Object.keys(review.worksheet.policies).length" :image-size="50" description="仅规则模式不检索制度" />
                </template>
              </el-tab-pane>
            </el-tabs>
          </div>

          <div v-if="canComment" class="card">
            <div class="card-title">{{ pendingHuman ? '人工复核' : '抽检意见' }}
              <span class="muted" style="font-weight: 400; font-size: 12px">{{ pendingHuman ? 'Agent 无法确认，由你给出结论' : '记录对 Agent 结论的意见，不改变单据状态' }}</span>
            </div>
            <el-form label-width="60px" size="default">
              <el-form-item label="结论">
                <el-radio-group v-model="human.decision">
                  <el-radio value="approve">通过</el-radio>
                  <el-radio value="reject">驳回</el-radio>
                  <el-radio value="request_materials">退回补充材料</el-radio>
                </el-radio-group>
              </el-form-item>
              <el-form-item label="意见">
                <el-input v-model="human.comment" type="textarea" :rows="3" maxlength="1000" show-word-limit
                          :placeholder="pendingHuman ? '说明判断依据，例如：票号为识别错误，已查验一致' : '例如：同意驳回 / 应为退回补材料，原因……'" />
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
              <span class="muted small">— {{ h.reviewer }}，{{ shortTime(h.at) }}<template v-if="h.agent_decision">（Agent：{{ DECISION_LABEL[h.agent_decision] }}）</template></span>
            </div>
          </div>

          <div v-if="c.audit_logs.length" class="card">
            <div class="card-title">状态流转</div>
            <el-timeline>
              <el-timeline-item v-for="(l, i) in c.audit_logs" :key="i" :timestamp="shortTime(l.at)" placement="top" size="small">
                <span>{{ l.from_label }} → <b>{{ l.to_label }}</b></span>
                <span class="muted small"> · {{ l.actor }}（{{ l.actor_type === 'agent' ? 'Agent' : l.actor_type === 'human' ? '人工' : '系统' }}）</span>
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
.left { scroll-margin-top: 70px; }
.small { font-size: 12px; }
.att { display: grid; grid-template-columns: minmax(0, 1fr) 260px; gap: 14px; align-items: start; }
.fields { max-height: 760px; overflow: auto; font-size: 13px; }
.field { display: flex; gap: 6px; align-items: baseline; flex-wrap: wrap; padding: 5px 8px; border-radius: 4px; }
.field:hover { background: #f5f7fa; }
.field.on { background: #fef0f0; }
.field .val { font-weight: 500; word-break: break-all; }
.verdict { margin-top: 14px; border-radius: 8px; padding: 12px 14px; background: #f5f7fa; }
.verdict.d-approve { background: #f0f9eb; }
.verdict.d-reject { background: #fef0f0; }
.verdict.d-request_materials { background: #fdf6ec; }
.reason { margin-top: 10px; line-height: 1.7; white-space: pre-wrap; }
.clause { margin-bottom: 12px; }
.clause-text { margin-top: 4px; line-height: 1.7; color: var(--fa-text-2); white-space: pre-wrap; }
.hr { display: flex; gap: 8px; align-items: baseline; flex-wrap: wrap; padding: 6px 0; border-top: 1px dashed var(--fa-border); }
@media (max-width: 1200px) {
  .layout { grid-template-columns: 1fr; }
  .att { grid-template-columns: 1fr; }
}
</style>
