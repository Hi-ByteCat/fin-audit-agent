<script setup lang="ts">
import { computed, onBeforeUnmount, onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, type ClaimRow } from '../api'
import { DECISION_LABEL, STATUSES, STATUS_TYPE, SUBTYPES, money } from '../utils'

const route = useRoute()
const router = useRouter()
const f = reactive({
  status: (route.query.status as string) || '',
  subtype: (route.query.subtype as string) || '',
  q: (route.query.q as string) || '',
  page: Number(route.query.page) || 1,
})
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
onMounted(() => load())
onBeforeUnmount(() => clearTimeout(timer))

const canBatch = computed(() => selected.value.filter((r) => r.status === 'submitted' && !r.running))
async function batch(mode: string) {
  let n = 0
  for (const r of canBatch.value) {
    try { await api.review(r.claim_no, mode); n++ } catch (e) { ElMessage.error(`${r.claim_no}：${(e as Error).message}`) }
  }
  ElMessage.success(`已提交 ${n} 张单据审核，完成后状态会自动更新`)
  load(true)
}
const title = computed(() => (f.status === 'pending_human' ? '人工复核' : '报销单'))
</script>

<template>
  <div class="page">
    <h1 class="page-title">{{ title }}</h1>
    <div v-if="f.status === 'pending_human'" class="card hint">这些单据 AI 拿不准（例如票据看不清、关键信息无法核实），需要你打开单据看原票后给出结论。</div>
    <div class="card">
      <div class="row" style="margin-bottom: 12px">
        <el-select v-model="f.status" placeholder="全部状态" clearable style="width: 140px" @change="apply()">
          <el-option v-for="s in STATUSES" :key="s.value" :value="s.value" :label="s.label" />
        </el-select>
        <el-select v-model="f.subtype" placeholder="全部类型" clearable style="width: 140px" @change="apply()">
          <el-option v-for="s in SUBTYPES" :key="s.value" :value="s.value" :label="s.label" />
        </el-select>
        <el-input v-model="f.q" placeholder="单号、事由或报销人" clearable style="width: 240px" @change="apply()" />
        <span class="spacer" />
        <template v-if="canBatch.length">
          <span class="muted">已选 {{ canBatch.length }} 张待审核</span>
          <el-button type="primary" size="small" @click="batch('agent')">交给 AI 审核</el-button>
          <el-button size="small" @click="batch('rules')">规则快审</el-button>
        </template>
        <span v-else class="muted">共 {{ total }} 张{{ f.status === 'submitted' || !f.status ? '，勾选待审核的单据可以批量审核' : '' }}</span>
      </div>
      <el-table :data="rows" v-loading="loading" row-class-name="clickable" @selection-change="(v: ClaimRow[]) => (selected = v)"
                @row-click="(r: ClaimRow, col: any) => col?.type !== 'selection' && router.push(`/claims/${r.claim_no}`)">
        <el-table-column type="selection" width="40" :selectable="(r: ClaimRow) => r.status === 'submitted' && !r.running" />
        <el-table-column label="单号" width="150">
          <template #default="{ row }"><span class="mono">{{ row.claim_no }}</span><el-tag v-if="row.uploaded" size="small" type="primary" effect="plain" style="margin-left: 4px">新</el-tag></template>
        </el-table-column>
        <el-table-column prop="subtype_label" label="类型" width="100" />
        <el-table-column prop="title" label="事由" min-width="190" show-overflow-tooltip />
        <el-table-column label="报销人" width="110"><template #default="{ row }"><div>{{ row.employee }}</div><div class="muted small">{{ row.department }}</div></template></el-table-column>
        <el-table-column label="金额" width="120" align="right"><template #default="{ row }"><span class="num">{{ money(row.total) }}</span></template></el-table-column>
        <el-table-column prop="submit_date" label="提交日期" width="105" />
        <el-table-column label="状态" width="110">
          <template #default="{ row }">
            <el-tag v-if="row.running" type="primary" size="small">审核中…</el-tag>
            <el-tag v-else :type="STATUS_TYPE[row.status]" size="small">{{ row.status_label }}</el-tag>
          </template>
        </el-table-column>
        <el-table-column label="审核意见" min-width="260">
          <template #default="{ row }">
            <template v-if="row.last_decision">
              <div class="reason" :class="`d-${row.last_decision}`">{{ row.last_reason }}</div>
              <div class="muted small">{{ row.last_mode }}：{{ DECISION_LABEL[row.last_decision] }}</div>
            </template>
            <span v-else class="muted">—</span>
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
.hint { background: #fdf6ec; border-color: #faecd8; color: #8a6d3b; margin-bottom: 16px; }
.reason { line-height: 1.5; font-size: 13px; }
.reason.d-reject { color: #c45656; }
.reason.d-request_materials, .reason.d-escalate { color: #b88230; }
:deep(.clickable) { cursor: pointer; }
</style>
