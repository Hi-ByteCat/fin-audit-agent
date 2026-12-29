<script setup lang="ts">
import { onMounted, reactive, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { ElMessage } from 'element-plus'
import { api, type ClaimRow } from '../api'
import { DECISION_LABEL, DECISION_TYPE, MODE_LABEL, STATUSES, STATUS_TYPE, SUBTYPES, money } from '../utils'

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

async function load() {
  loading.value = true
  try {
    const r = await api.claims({ ...f, size: 20 })
    rows.value = r.items
    total.value = r.total
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    loading.value = false
  }
}

function apply(page = 1) {
  f.page = page
  const query: Record<string, string> = {}
  for (const [k, v] of Object.entries(f)) if (v && !(k === 'page' && v === 1)) query[k] = String(v)
  router.replace({ query })
}
onMounted(load)
</script>

<template>
  <div class="page">
    <h1 class="page-title">{{ f.status === 'pending_human' ? '人工复核' : '单据' }}</h1>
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
        <span class="muted">共 {{ total }} 张</span>
      </div>
      <el-table :data="rows" v-loading="loading" size="default" class="clickable" @row-click="(r: ClaimRow) => router.push(`/claims/${r.claim_no}`)">
        <el-table-column prop="claim_no" label="单号" width="140"><template #default="{ row }"><span class="mono">{{ row.claim_no }}</span></template></el-table-column>
        <el-table-column prop="subtype_label" label="类型" width="110" />
        <el-table-column prop="title" label="事由" min-width="240" show-overflow-tooltip />
        <el-table-column label="报销人" width="150"><template #default="{ row }">{{ row.employee }} <span class="muted">· {{ row.department }}</span></template></el-table-column>
        <el-table-column label="金额" width="130" align="right"><template #default="{ row }"><span class="num">{{ money(row.total) }}</span></template></el-table-column>
        <el-table-column prop="attachments" label="附件" width="60" align="center" />
        <el-table-column prop="submit_date" label="提交日期" width="110" />
        <el-table-column label="状态" width="110"><template #default="{ row }"><el-tag :type="STATUS_TYPE[row.status]" size="small">{{ row.status_label }}</el-tag></template></el-table-column>
        <el-table-column label="最近审核" width="150">
          <template #default="{ row }">
            <template v-if="row.last_decision">
              <el-tag :type="DECISION_TYPE[row.last_decision]" size="small" effect="plain">{{ DECISION_LABEL[row.last_decision] }}</el-tag>
              <span class="muted small"> {{ MODE_LABEL[row.last_mode] }}</span>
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
</style>
