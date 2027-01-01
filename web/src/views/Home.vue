<script setup lang="ts">
// 我的待办：顶部四个数字，下面按“该怎么处理”分组的一张表；高风险单据不能批量通过。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { RISK_LABEL, RISK_TYPE, SUGGEST_LABEL, ago, dataVersion, firstVisit, money, reviewer, tourNonce } from '../utils'

interface Item {
  claim_no: string; title: string; subtype_label: string; employee: string; department: string; total: number
  submit_date: string; status: string; attachments: number; decision: string | null; mode: string | null
  reason: string; reviewed_at: string; risk: string; risk_why: string[]
}
interface HomeData {
  unreviewed: number; groups: { review: Item[]; approve: Item[]; return: Item[] }
  today_reviews: number; avg_seconds: number | null; today_confirmed: number; done: number; running: number; llm: boolean
}
type Tab = 'review' | 'approve' | 'return'

const router = useRouter()
const route = useRoute()
const d = ref<HomeData | null>(null)
const loading = ref(true)
const tab = ref<Tab>('review')
const selected = ref<Item[]>([])
let timer: number | undefined
let picked = false

async function load() {
  try {
    d.value = (await api.home()) as HomeData
    if (!picked) { // 第一次打开时落在有单据的那一组
      picked = true
      tab.value = (['review', 'return', 'approve'] as Tab[]).find((k) => d.value!.groups[k].length) || 'review'
    }
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
  clearTimeout(timer)
  if (d.value?.running) timer = window.setTimeout(load, 3000) // 有单据正在初审：定时刷新
}
onMounted(async () => {
  await load()
  if (firstVisit('home') || route.query.tour) tour.value = true
})
onBeforeUnmount(() => clearTimeout(timer))
watch(dataVersion, load)

const rows = computed(() => d.value?.groups[tab.value] || [])
const sum = (xs: Item[]) => xs.reduce((s, i) => s + i.total, 0)
const kpis = computed(() => {
  const g = d.value?.groups
  if (!g) return []
  return [
    { key: 'review' as Tab, label: '需要你复核', n: g.review.length, sub: `${money(sum(g.review))}`, cls: 'k-review' },
    { key: 'approve' as Tab, label: '建议通过', n: g.approve.length,
      sub: `${money(sum(g.approve))} · 可批量 ${g.approve.filter((i) => i.risk !== 'high').length} 张`, cls: 'k-approve' },
    { key: 'return' as Tab, label: '建议退回或驳回', n: g.return.length,
      sub: `驳回 ${g.return.filter((i) => i.decision === 'reject').length} · 补材料 ${g.return.filter((i) => i.decision === 'request_materials').length}`, cls: 'k-return' },
  ]
})
const TAB_HINT: Record<Tab, string> = {
  review: '系统拿不准，需要你看原票后决定',
  approve: '各项核对都符合制度。低、中风险的可以勾选后批量通过，高风险的请逐张打开确认',
  return: '发现不符合制度的地方，请打开核对后再退回或驳回',
}

async function approveOne(i: Item) {
  await api.human(i.claim_no, { decision: 'approve', comment: '', reviewer: reviewer.value })
  ElMessage.success(`${i.claim_no} 已通过`)
  load()
}
async function approveSelected() {
  const nos = selected.value.map((i) => i.claim_no)
  await ElMessageBox.confirm(`按初审建议通过这 ${nos.length} 张单据，合计 ${money(sum(selected.value))}？`, '批量通过',
    { type: 'info', confirmButtonText: '通过' })
  const r = await api.confirm(nos, reviewer.value)
  ElMessage.success(`已通过 ${r.confirmed.length} 张`)
  selected.value = []
  load()
}
const open = (i: Item) => router.push(`/claims/${i.claim_no}`)
const sortTotal = (a: Item, b: Item) => a.total - b.total
const sortWait = (a: Item, b: Item) => a.reviewed_at.localeCompare(b.reviewed_at)
const RISK_ORDER: Record<string, number> = { high: 2, medium: 1, low: 0 }
const sortRisk = (a: Item, b: Item) => RISK_ORDER[a.risk] - RISK_ORDER[b.risk]

const tour = ref(false)
watch(tourNonce, () => (tour.value = true))
</script>

<template>
  <div class="page" v-loading="loading">
    <template v-if="d">
      <div id="t-kpi" class="kpis">
        <div v-for="k in kpis" :key="k.key" class="card kpi clickable" :class="[k.cls, { on: tab === k.key }]" @click="tab = k.key">
          <div class="k-label">{{ k.label }}</div>
          <div class="k-n num">{{ k.n }}<span class="unit">张</span></div>
          <div class="k-sub">{{ k.sub }}</div>
        </div>
        <div class="card kpi">
          <div class="k-label">今天</div>
          <div class="k-n num">{{ d.today_confirmed }}<span class="unit">张已确认</span></div>
          <div class="k-sub">
            初审 {{ d.today_reviews }} 张<template v-if="d.avg_seconds"> · 平均 {{ d.avg_seconds }} 秒</template>
            <template v-if="d.running"> · <span class="run">{{ d.running }} 张初审中</span></template>
          </div>
        </div>
      </div>

      <div id="t-list" class="card">
        <div class="toolbar">
          <el-radio-group v-model="tab" @change="selected = []">
            <el-radio-button value="review">需要你复核 {{ d.groups.review.length }}</el-radio-button>
            <el-radio-button value="approve">建议通过 {{ d.groups.approve.length }}</el-radio-button>
            <el-radio-button value="return">建议退回或驳回 {{ d.groups.return.length }}</el-radio-button>
          </el-radio-group>
          <span class="muted small">{{ TAB_HINT[tab] }}</span>
          <span class="spacer" />
          <template v-if="tab === 'approve' && rows.length">
            <span v-if="selected.length" class="muted small">已选 {{ selected.length }} 张，合计 <b class="num">{{ money(sum(selected)) }}</b></span>
            <el-button type="success" :disabled="!selected.length" @click="approveSelected">批量通过</el-button>
          </template>
        </div>

        <el-table :key="tab" :data="rows" row-class-name="clickable" :default-sort="{ prop: 'total', order: 'descending' }"
                  @row-click="open" @selection-change="(v: Item[]) => (selected = v)">
          <el-table-column v-if="tab === 'approve'" type="selection" width="42" :selectable="(r: Item) => r.risk !== 'high'" />
          <el-table-column label="单据" min-width="220">
            <template #default="{ row }">
              <div class="t1">{{ row.title }}</div>
              <div class="muted small"><span class="mono">{{ row.claim_no }}</span> · {{ row.subtype_label }}</div>
            </template>
          </el-table-column>
          <el-table-column label="报销人" width="120">
            <template #default="{ row }"><div>{{ row.employee }}</div><div class="muted small">{{ row.department }}</div></template>
          </el-table-column>
          <el-table-column label="附件" width="64" align="center"><template #default="{ row }"><span class="muted">{{ row.attachments }} 张</span></template></el-table-column>
          <el-table-column prop="total" label="金额" width="120" align="right" sortable :sort-method="sortTotal">
            <template #default="{ row }"><span class="amount" :class="{ big: row.total >= 10000 }">{{ money(row.total) }}</span></template>
          </el-table-column>
          <el-table-column label="风险" width="76" align="center" sortable :sort-method="sortRisk">
            <template #default="{ row }">
              <el-tooltip :content="row.risk_why.join('；') || '金额较小，各项核对无异常'" placement="top">
                <el-tag :type="RISK_TYPE[row.risk]" size="small" :effect="row.risk === 'high' ? 'dark' : 'light'">{{ RISK_LABEL[row.risk] }}</el-tag>
              </el-tooltip>
            </template>
          </el-table-column>
          <el-table-column :label="tab === 'review' ? '需要确认的内容' : tab === 'approve' ? '初审结果' : '发现的问题'" min-width="240">
            <template #default="{ row }">
              <span v-if="tab === 'return'" class="sug" :class="row.decision">{{ SUGGEST_LABEL[row.decision] }}</span>
              <span class="why" :class="tab">{{ row.reason }}</span>
            </template>
          </el-table-column>
          <el-table-column label="初审" width="90" sortable :sort-method="sortWait">
            <template #default="{ row }"><span class="muted small">{{ ago(row.reviewed_at) }}</span></template>
          </el-table-column>
          <el-table-column label="" width="130" align="right">
            <template #default="{ row }">
              <template v-if="tab === 'approve'">
                <el-button link type="primary" @click.stop="open(row)">查看</el-button>
                <el-button v-if="row.risk !== 'high'" link type="success" @click.stop="approveOne(row)">通过</el-button>
              </template>
              <el-button v-else link type="primary" @click.stop="open(row)">{{ tab === 'review' ? '去复核' : '去处理' }}</el-button>
            </template>
          </el-table-column>
          <template #empty>
            <div class="empty">
              {{ tab === 'review' ? '没有需要你复核的单据' : tab === 'approve' ? '没有建议通过的单据' : '没有建议退回或驳回的单据' }}
            </div>
          </template>
        </el-table>
      </div>
    </template>

    <el-tour v-model="tour" :z-index="3000">
      <el-tour-step title="我的待办" description="每张单据提交后，系统先做初审，给出处理建议；最终结论由你来确认。" />
      <el-tour-step target="#t-kpi" title="三类待办" description="需要你复核的是系统拿不准的；建议通过的可以抽查后批量通过；建议退回或驳回的请核对问题后处理。点数字切换。" placement="bottom" />
      <el-tour-step target="#t-list" title="待办列表" description="可以按金额、风险排序。高风险（大额、票据看不清）的单据不能批量通过，需要逐张打开看原票。" placement="top" />
    </el-tour>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 14px; }
.kpis .card + .card { margin-top: 0; }
.kpi { padding: 14px 18px; border-top: 3px solid transparent; }
.kpi.on { box-shadow: 0 2px 10px rgba(31, 45, 61, 0.08); }
.k-review { border-top-color: #e6a23c; }
.k-approve { border-top-color: #67c23a; }
.k-return { border-top-color: #f56c6c; }
.k-label { color: var(--fa-text-2); font-size: 13px; }
.k-n { font-size: 28px; font-weight: 600; margin: 4px 0 2px; color: #1f2d3d; }
.unit { font-size: 13px; font-weight: 400; color: var(--fa-text-3); margin-left: 4px; }
.k-sub { font-size: 12px; color: var(--fa-text-3); }
.run { color: #2f7cf6; }
.t1 { font-weight: 500; color: #303133; }
.sug { font-size: 12px; padding: 1px 6px; border-radius: 3px; margin-right: 6px; }
.sug.reject { color: #c45656; background: #fef0f0; }
.sug.request_materials { color: #b88230; background: #fdf6ec; }
.why { font-size: 13px; color: var(--fa-text-2); }
.why.review { color: #b88230; }
.why.return { color: #c45656; }
.empty { padding: 24px 0; color: var(--fa-text-3); }
:deep(.clickable) { cursor: pointer; }
</style>
