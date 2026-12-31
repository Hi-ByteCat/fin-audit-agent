<script setup lang="ts">
// 我的待办：初审给出建议后，按“该怎么处理”分成三组；审核员确认后单据才流转。
import { computed, onBeforeUnmount, onMounted, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { SUGGEST_LABEL, firstVisit, money, reviewer, tourNonce } from '../utils'

interface Item {
  claim_no: string; title: string; subtype_label: string; employee: string; department: string; total: number
  submit_date: string; status: string; decision: string | null; mode: string | null; reason: string; at: string
}
interface HomeData {
  unreviewed: number; groups: { review: Item[]; approve: Item[]; return: Item[] }
  today_reviews: number; today_confirmed: number; done: number; running: number; llm: boolean
}

const router = useRouter()
const route = useRoute()
const d = ref<HomeData | null>(null)
const loading = ref(true)
const selected = ref<Item[]>([])
const busy = ref(false)
const batchN = ref(10)
let timer: number | undefined

async function load() {
  try {
    d.value = (await api.home()) as HomeData
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
  clearTimeout(timer)
  if (d.value?.running) timer = window.setTimeout(load, 3000) // 初审进行中：定时刷新
}
onMounted(async () => {
  await load()
  if (firstVisit('home') || route.query.tour) tour.value = true
})
onBeforeUnmount(() => clearTimeout(timer))

const total = computed(() => (d.value ? d.value.groups.review.length + d.value.groups.approve.length + d.value.groups.return.length : 0))

async function startQueue(mode: string) {
  busy.value = true
  try {
    const r = await api.reviewQueue(mode, batchN.value)
    const n = Object.keys(r.jobs).length
    ElMessage.success(n ? `已开始初审 ${n} 张，完成后会出现在下面的待办里` : '没有可以初审的单据')
    await load()
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
  }
}

async function approveOne(i: Item) {
  await api.human(i.claim_no, { decision: 'approve', comment: '', reviewer: reviewer.value })
  ElMessage.success(`${i.claim_no} 已通过`)
  load()
}
async function approveSelected() {
  const nos = selected.value.map((i) => i.claim_no)
  await ElMessageBox.confirm(`按初审建议通过这 ${nos.length} 张单据？`, '批量通过', { type: 'info', confirmButtonText: '通过' })
  const r = await api.confirm(nos, reviewer.value)
  ElMessage.success(`已通过 ${r.confirmed.length} 张`)
  selected.value = []
  load()
}

async function resetAll() {
  await ElMessageBox.confirm('清除演示中的全部初审结果、复核记录和新建的报销单，恢复到初始数据。确定吗？', '重置演示环境', { type: 'warning' })
  await api.resetAll()
  ElMessage.success('已重置')
  load()
}
const open = (i: Item) => router.push(`/claims/${i.claim_no}`)

// 使用引导
const tour = ref(false)
watch(tourNonce, () => (tour.value = true))
</script>

<template>
  <div class="page" v-loading="loading">
    <template v-if="d">
      <div class="row head">
        <h1 class="page-title" style="margin: 0">我的待办</h1>
        <span class="muted">共 {{ total }} 张等你处理 · 今天已确认 {{ d.today_confirmed }} 张</span>
        <span class="spacer" />
        <el-button size="small" @click="router.push('/quick')">票据快检</el-button>
        <el-button size="small" text @click="resetAll">重置演示环境</el-button>
      </div>

      <!-- 还没初审的单据 -->
      <div v-if="d.unreviewed || d.running" id="t-queue" class="card queue">
        <div>
          <div class="q-title">
            <template v-if="d.running">正在初审 {{ d.running }} 张…</template>
            <template v-else>{{ d.unreviewed }} 张新提交的单据还没有初审</template>
          </div>
          <div class="muted small">
            系统会逐项核对制度、查验发票，并给出处理建议。正式环境中单据一提交就自动初审，演示环境请手动开始。
          </div>
        </div>
        <span class="spacer" />
        <el-select v-model="batchN" size="default" style="width: 96px" :disabled="busy">
          <el-option v-for="n in [5, 10, 20]" :key="n" :value="n" :label="`${n} 张`" />
        </el-select>
        <el-tooltip content="核对制度、查验发票，看不清的票据会自动核实；每张约 10–15 秒" :disabled="!d.llm">
          <el-button type="primary" :loading="busy" :disabled="!d.llm" @click="startQueue('agent')">开始智能初审</el-button>
        </el-tooltip>
        <el-tooltip content="只按制度逐项核对，不调用大模型，几乎立刻完成；看不清的票据会交给你复核">
          <el-button :loading="busy" @click="startQueue('rules')">规则初审</el-button>
        </el-tooltip>
      </div>

      <!-- 需要你复核 -->
      <div id="t-review" class="card group g-review">
        <div class="g-head">
          <span class="g-dot" />
          <span class="g-title">需要你复核</span>
          <span class="g-count">{{ d.groups.review.length }}</span>
          <span class="muted small">系统拿不准（票据看不清、关键信息无法核实），需要你看原票后决定</span>
        </div>
        <el-table v-if="d.groups.review.length" :data="d.groups.review" size="small" row-class-name="clickable" @row-click="open">
          <el-table-column label="单据" min-width="260">
            <template #default="{ row }">
              <div class="t1">{{ row.title }}</div>
              <div class="muted small">{{ row.claim_no }} · {{ row.employee }} · {{ row.department }}</div>
            </template>
          </el-table-column>
          <el-table-column label="金额" width="130" align="right"><template #default="{ row }"><span class="num">{{ money(row.total) }}</span></template></el-table-column>
          <el-table-column label="需要确认的内容" min-width="300"><template #default="{ row }"><span class="why warn">{{ row.reason }}</span></template></el-table-column>
          <el-table-column label="" width="110" align="right">
            <template #default="{ row }"><el-button size="small" type="warning" plain @click.stop="open(row)">去复核</el-button></template>
          </el-table-column>
        </el-table>
        <div v-else class="empty">没有需要你复核的单据</div>
      </div>

      <!-- 建议通过 -->
      <div id="t-approve" class="card group g-approve">
        <div class="g-head">
          <span class="g-dot" />
          <span class="g-title">建议通过</span>
          <span class="g-count">{{ d.groups.approve.length }}</span>
          <span class="muted small">各项核对都符合制度。可以抽查后勾选，批量通过</span>
          <span class="spacer" />
          <el-button v-if="d.groups.approve.length" size="small" type="success" :disabled="!selected.length" @click="approveSelected">
            通过所选{{ selected.length ? ` ${selected.length} 张` : '' }}
          </el-button>
        </div>
        <el-table v-if="d.groups.approve.length" :data="d.groups.approve" size="small" row-class-name="clickable"
                  @row-click="open" @selection-change="(v: Item[]) => (selected = v)">
          <el-table-column type="selection" width="40" />
          <el-table-column label="单据" min-width="260">
            <template #default="{ row }">
              <div class="t1">{{ row.title }}</div>
              <div class="muted small">{{ row.claim_no }} · {{ row.employee }} · {{ row.department }}</div>
            </template>
          </el-table-column>
          <el-table-column label="金额" width="130" align="right"><template #default="{ row }"><span class="num">{{ money(row.total) }}</span></template></el-table-column>
          <el-table-column label="初审结果" min-width="300"><template #default="{ row }"><span class="why">{{ row.reason }}</span></template></el-table-column>
          <el-table-column label="" width="150" align="right">
            <template #default="{ row }">
              <el-button size="small" text @click.stop="open(row)">查看</el-button>
              <el-button size="small" type="success" plain @click.stop="approveOne(row)">通过</el-button>
            </template>
          </el-table-column>
        </el-table>
        <div v-else class="empty">没有建议通过的单据</div>
      </div>

      <!-- 建议退回或驳回 -->
      <div id="t-return" class="card group g-return">
        <div class="g-head">
          <span class="g-dot" />
          <span class="g-title">建议退回或驳回</span>
          <span class="g-count">{{ d.groups.return.length }}</span>
          <span class="muted small">发现不符合制度的地方。请打开核对问题，确认后再退回或驳回</span>
        </div>
        <el-table v-if="d.groups.return.length" :data="d.groups.return" size="small" row-class-name="clickable" @row-click="open">
          <el-table-column label="单据" min-width="260">
            <template #default="{ row }">
              <div class="t1">{{ row.title }}</div>
              <div class="muted small">{{ row.claim_no }} · {{ row.employee }} · {{ row.department }}</div>
            </template>
          </el-table-column>
          <el-table-column label="金额" width="130" align="right"><template #default="{ row }"><span class="num">{{ money(row.total) }}</span></template></el-table-column>
          <el-table-column label="发现的问题" min-width="300">
            <template #default="{ row }">
              <el-tag size="small" :type="row.decision === 'reject' ? 'danger' : 'warning'" effect="plain">{{ SUGGEST_LABEL[row.decision] }}</el-tag>
              <span class="why bad">{{ row.reason }}</span>
            </template>
          </el-table-column>
          <el-table-column label="" width="110" align="right">
            <template #default="{ row }"><el-button size="small" plain @click.stop="open(row)">去处理</el-button></template>
          </el-table-column>
        </el-table>
        <div v-else class="empty">没有建议退回或驳回的单据</div>
      </div>

      <div v-if="!total && !d.running" class="muted hint">
        目前没有待办。{{ d.unreviewed ? '点上方“开始智能初审”，系统核对完会把单据分到这三组里。' : '' }}
        也可以<router-link to="/new">新建一张报销单</router-link>，或到<router-link to="/claims">报销单</router-link>里查看已处理的单据。
      </div>
    </template>

    <el-tour v-model="tour" :z-index="3000">
      <el-tour-step title="欢迎使用" description="这里是你的待办。系统先对每张报销单做初审，给出处理建议；最终结论由你来确认。" />
      <el-tour-step target="#t-queue" title="开始初审" description="新提交的单据在这里。演示环境里点“开始智能初审”，系统会核对制度、查验发票。" placement="bottom" />
      <el-tour-step target="#t-review" title="需要你复核" description="系统拿不准的单据。打开后看原票，给出通过、退回或驳回。" placement="bottom" />
      <el-tour-step target="#t-approve" title="建议通过" description="各项都符合制度。可以抽查几张，然后勾选批量通过。" placement="top" />
      <el-tour-step target="#t-return" title="建议退回或驳回" description="发现了问题。打开看具体哪一项不符合、证据在原票哪里，确认后处理。" placement="top" />
    </el-tour>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.head { margin-bottom: 16px; }
.queue { display: flex; align-items: center; gap: 12px; margin-bottom: 16px; border-color: #b3d8ff; background: #f5f9ff; }
.q-title { font-size: 15px; font-weight: 600; margin-bottom: 4px; }
.group { padding-top: 14px; }
.g-head { display: flex; align-items: center; gap: 10px; margin-bottom: 8px; flex-wrap: wrap; }
.g-dot { width: 10px; height: 10px; border-radius: 50%; }
.g-review .g-dot { background: #e6a23c; }
.g-approve .g-dot { background: #67c23a; }
.g-return .g-dot { background: #f56c6c; }
.g-title { font-size: 16px; font-weight: 600; }
.g-count { font-size: 16px; font-weight: 600; color: var(--fa-text-2); margin-right: 6px; }
.t1 { font-weight: 500; color: #303133; }
.why { font-size: 13px; color: var(--fa-text-2); margin-left: 6px; }
.why.warn { color: #b88230; margin-left: 0; }
.why.bad { color: #c45656; }
.empty { color: var(--fa-text-3); font-size: 13px; padding: 10px 0 4px 20px; }
.hint { margin-top: 16px; text-align: center; line-height: 1.8; }
:deep(.clickable) { cursor: pointer; }
</style>
