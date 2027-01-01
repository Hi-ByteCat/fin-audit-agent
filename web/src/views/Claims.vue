<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref, watch } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, type ClaimRow } from '../api'
import { RISK_LABEL, RISK_TYPE, SUGGEST_LABEL, STATUSES, STATUS_TYPE, SUBTYPES, dataVersion, money } from '../utils'

const route = useRoute()
const router = useRouter()
const f = reactive({
  status: (route.query.status as string) || '',
  subtype: (route.query.subtype as string) || '',
  q: (route.query.q as string) || '',
  dept: (route.query.dept as string) || '',
  sort: (route.query.sort as string) || '',
  page: Number(route.query.page) || 1,
})
const depts = ref<string[]>([])
const rows = ref<ClaimRow[]>([])
const total = ref(0)
const loading = ref(false)
const selected = ref<ClaimRow[]>([])
let timer: number | undefined

async function load(quiet = false) {
  if (!quiet) loading.value = true
  try {
    const r = await api.claims({ ...f, size: 20 })
    rows.value = r.items
    total.value = r.total
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
  // 有单据在审核中时每 3 秒刷新一次
  clearTimeout(timer)
  if (rows.value.some((r) => r.running)) timer = window.setTimeout(() => load(true), 3000)
}

function apply(page = 1) {
  f.page = page
  const query: Record<string, string> = {}
  for (const [k, v] of Object.entries(f)) if (v && !(k === 'page' && v === 1)) query[k] = String(v)
  router.replace({ query })
}
onMounted(async () => {
  load()
  try { depts.value = await api.departments() } catch { /* 不影响列表 */ }
})
watch(dataVersion, () => load(true))
const SORT_OF: Record<string, string> = { 'total:ascending': 'amount_asc', 'total:descending': 'amount_desc',
  'submit_date:ascending': 'date_asc', 'submit_date:descending': 'date_desc' }
function onSort({ prop, order }: { prop: string; order: string | null }) {
  f.sort = order ? SORT_OF[`${prop}:${order}`] || '' : ''
  apply()
}
const defaultSort = computed(() => {
  const m = Object.entries(SORT_OF).find(([, v]) => v === f.sort)
  if (!m) return undefined
  const [prop, order] = m[0].split(':')
  return { prop, order: order as 'ascending' | 'descending' }
})
async function reviewOne(r: ClaimRow, mode: string) {
  try {
    await api.review(r.claim_no, mode)
    ElMessage.success(`${r.claim_no} 已开始初审`)
    load(true)
  } catch (e) {
    ElMessage.error((e as Error).message)
  }
}
onBeforeUnmount(() => clearTimeout(timer))

const canBatch = computed(() => selected.value.filter((r) => r.status === 'submitted' && !r.running))
async function batch(mode: string) {
  let n = 0
  for (const r of canBatch.value) {
    try { await api.review(r.claim_no, mode); n++ } catch (e) { ElMessage.error(`${r.claim_no}：${(e as Error).message}`) }
  }
  ElMessage.success(`已开始初审 ${n} 张，完成后状态会自动更新`)
  load(true)
}
</script>

<template>
  <div class="page">
    <div class="card">
      <div class="toolbar">
        <el-select v-model="f.status" placeholder="全部状态" clearable style="width: 140px" @change="apply()">
          <el-option v-for="s in STATUSES" :key="s.value" :value="s.value" :label="s.label" />
        </el-select>
        <el-select v-model="f.subtype" placeholder="全部类型" clearable style="width: 140px" @change="apply()">
          <el-option v-for="s in SUBTYPES" :key="s.value" :value="s.value" :label="s.label" />
        </el-select>
        <el-select v-model="f.dept" placeholder="全部部门" clearable filterable style="width: 150px" @change="apply()">
          <el-option v-for="d in depts" :key="d" :value="d" :label="d" />
        </el-select>
        <el-input v-model="f.q" placeholder="单号、事由或报销人" clearable style="width: 220px" @change="apply()" />
        <span class="spacer" />
        <template v-if="canBatch.length">
          <span class="muted">已选 {{ canBatch.length }} 张待初审</span>
          <el-button type="primary" size="small" @click="batch('agent')">智能初审</el-button>
          <el-button size="small" @click="batch('rules')">规则初审</el-button>
        </template>
        <span v-else class="muted">共 {{ total }} 张</span>
      </div>
      <el-table :data="rows" v-loading="loading" row-class-name="clickable" :default-sort="defaultSort" @sort-change="onSort" @selection-change="(v: ClaimRow[]) => (selected = v)"
                @row-click="(r: ClaimRow, col: any) => col?.type !== 'selection' && router.push(`/claims/${r.claim_no}`)">
        <el-table-column type="selection" width="40" :selectable="(r: ClaimRow) => r.status === 'submitted' && !r.running" />
        <el-table-column label="单据" min-width="200">
          <template #default="{ row }">
            <div class="t1">{{ row.title }}</div>
            <div class="muted small"><span class="mono">{{ row.claim_no }}</span> · {{ row.subtype_label }}
              <el-tag v-if="row.uploaded" size="small" type="primary" effect="plain">新</el-tag></div>
          </template>
        </el-table-column>
        <el-table-column label="报销人" width="110"><template #default="{ row }"><div>{{ row.employee }}</div><div class="muted small">{{ row.department }}</div></template></el-table-column>
        <el-table-column prop="total" label="金额" width="125" align="right" sortable="custom">
          <template #default="{ row }"><span class="amount" :class="{ big: row.total >= 10000 }">{{ money(row.total) }}</span></template>
        </el-table-column>
        <el-table-column prop="submit_date" label="提交日期" width="110" sortable="custom" />
        <el-table-column label="状态" width="96">
          <template #default="{ row }">
            <el-tag v-if="row.running" type="primary" size="small">初审中…</el-tag>
            <el-tag v-else :type="STATUS_TYPE[row.status]" size="small">{{ row.status_label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="风险" width="64" align="center">
          <template #default="{ row }">
            <el-tag v-if="row.risk" :type="RISK_TYPE[row.risk]" size="small" :effect="row.risk === 'high' ? 'dark' : 'light'">{{ RISK_LABEL[row.risk] }}</el-tag>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="初审建议" min-width="220">
          <template #default="{ row }">
            <template v-if="row.last_decision">
              <div class="reason" :class="`d-${row.last_decision}`">{{ row.last_reason }}</div>
              <div class="muted small">{{ row.last_mode }}：{{ SUGGEST_LABEL[row.last_decision] }}</div>
            </template>
            <span v-else class="muted">—</span>
          </template>
        </el-table-column>
        <el-table-column label="操作" width="110" align="right">
          <template #default="{ row }">
            <template v-if="row.status === 'submitted' && !row.running">
              <el-button link type="primary" @click.stop="reviewOne(row, 'agent')">初审</el-button>
              <el-button link @click.stop="reviewOne(row, 'rules')">规则</el-button>
            </template>
            <el-button v-else-if="row.status === 'pending_human' || row.status === 'pending_confirm'" link type="primary" @click.stop="router.push(`/claims/${row.claim_no}`)">处理</el-button>
            <el-button v-else link @click.stop="router.push(`/claims/${row.claim_no}`)">查看</el-button>
          </template>
        </el-table-column>
      </el-table>
      <el-pagination style="margin-top: 12px; justify-content: flex-end" layout="prev, pager, next" :total="total" :page-size="20"
                     :current-page="f.page" @current-change="apply" />
    </div>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.reason { line-height: 1.5; font-size: 13px; }
.t1 { font-weight: 500; color: #303133; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; }
.reason.d-reject { color: #c45656; }
.reason.d-request_materials, .reason.d-escalate { color: #b88230; }
:deep(.clickable) { cursor: pointer; }
</style>
