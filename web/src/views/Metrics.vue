<script setup lang="ts">
// 运营看板：从业务库实时统计；离线评测放在第二个标签页。
import { computed, onMounted, ref, watch } from 'vue'
import { useRouter } from 'vue-router'
import { api } from '../api'
import OfflineEval from '../components/OfflineEval.vue'
import { dataVersion, money, pct } from '../utils'

interface Dept { name: string; total: number; approved: number; returned: number; pending: number; unreviewed: number }
interface Ops {
  claims: number; reviewed: number; unreviewed: number; suggestions: [string, number][]
  confirmed: number; adoption: number | null; judged: number
  approved_amount: number; blocked_amount: number; pending_amount: number
  reasons: [string, number][]; departments: Dept[]
  modes: { mode: string; count: number; avg_seconds: number }[]
  experiences: { active: number; applied: number; helped: number; hurt: number }
}
const router = useRouter()
const tab = ref('ops')
const o = ref<Ops | null>(null)
async function load() { o.value = (await api.ops()) as Ops }
onMounted(load)
watch(dataVersion, load)

const maxReason = computed(() => Math.max(1, ...(o.value?.reasons || []).map((r) => r[1])))
const sugTotal = computed(() => (o.value?.suggestions || []).reduce((s, x) => s + x[1], 0) || 1)
const SUG_COLOR: Record<string, string> = { 通过: '#67c23a', 驳回: '#f56c6c', 退回补充材料: '#e6a23c', 转人工复核: '#909399' }
const passRate = (d: Dept) => (d.approved + d.returned ? d.approved / (d.approved + d.returned) : null)
</script>

<template>
  <div class="page">
    <el-tabs v-model="tab">
      <el-tab-pane label="运营看板" name="ops">
        <template v-if="o">
          <div class="kpis">
            <div class="card kpi">
              <div class="k-label">已初审</div>
              <div class="k-n num">{{ o.reviewed }}<span class="unit">/ {{ o.claims }} 张</span></div>
              <div class="k-sub">还有 {{ o.unreviewed }} 张未初审</div>
            </div>
            <div class="card kpi">
              <div class="k-label">审核员确认</div>
              <div class="k-n num">{{ o.confirmed }}<span class="unit">张</span></div>
              <div class="k-sub">待确认金额 {{ money(o.pending_amount) }}</div>
            </div>
            <div class="card kpi">
              <div class="k-label">初审建议采纳率
                <el-tooltip content="审核员最终结论与初审建议一致的比例（不含系统转人工的单据）"><span class="q">?</span></el-tooltip></div>
              <div class="k-n num">{{ o.adoption === null ? '—' : pct(o.adoption) }}</div>
              <div class="k-sub">基于 {{ o.judged }} 张已确认单据</div>
            </div>
            <div class="card kpi">
              <div class="k-label">拦截金额
                <el-tooltip content="最终被驳回或退回补材料的单据金额合计"><span class="q">?</span></el-tooltip></div>
              <div class="k-n num">{{ money(o.blocked_amount) }}</div>
              <div class="k-sub">已通过 {{ money(o.approved_amount) }}</div>
            </div>
          </div>

          <div class="grid">
            <div class="card">
              <div class="card-title">最常不符合的核对项</div>
              <div v-if="!o.reasons.length" class="muted small">还没有初审发现的问题</div>
              <div v-for="[t, n] in o.reasons" :key="t" class="bar-row">
                <span class="bl" :title="t">{{ t }}</span>
                <span class="bar"><i :style="{ width: `${(n / maxReason) * 100}%` }" /></span>
                <span class="bn num">{{ n }}</span>
              </div>
            </div>
            <div class="card">
              <div class="card-title">初审建议分布</div>
              <div class="stack">
                <i v-for="[k, n] in o.suggestions" :key="k" :style="{ width: `${(n / sugTotal) * 100}%`, background: SUG_COLOR[k] || '#c0c4cc' }" />
              </div>
              <div v-for="[k, n] in o.suggestions" :key="k" class="legend">
                <span class="dot" :style="{ background: SUG_COLOR[k] || '#c0c4cc' }" />{{ k }}<span class="spacer" /><span class="num">{{ n }} 张</span>
                <span class="muted num w">{{ pct(n / sugTotal) }}</span>
              </div>
              <div class="card-title" style="margin-top: 18px">初审方式</div>
              <div v-for="m in o.modes" :key="m.mode" class="legend">
                {{ m.mode }}<span class="spacer" /><span class="num">{{ m.count }} 次</span><span class="muted num w">平均 {{ m.avg_seconds }} 秒</span>
              </div>
              <div class="card-title" style="margin-top: 18px">经验库</div>
              <div class="legend">生效经验<span class="spacer" /><span class="num">{{ o.experiences.active }} 条</span></div>
              <div class="legend">累计触发<span class="spacer" /><span class="num">{{ o.experiences.applied }} 次</span>
                <span class="muted num w">判对 {{ o.experiences.helped }} · 判错 {{ o.experiences.hurt }}</span></div>
            </div>
          </div>

          <div class="card">
            <div class="card-title">各部门情况</div>
            <el-table :data="o.departments" size="small" :default-sort="{ prop: 'total', order: 'descending' }"
                      row-class-name="clickable" @row-click="(d: Dept) => router.push({ path: '/claims', query: { dept: d.name } })">
              <el-table-column prop="name" label="部门" min-width="140" />
              <el-table-column prop="total" label="单据" width="90" align="right" sortable />
              <el-table-column prop="unreviewed" label="未初审" width="90" align="right" sortable />
              <el-table-column prop="pending" label="待确认" width="90" align="right" sortable />
              <el-table-column prop="approved" label="已通过" width="90" align="right" sortable />
              <el-table-column prop="returned" label="驳回 / 退回" width="110" align="right" sortable />
              <el-table-column label="合规率" width="160" align="right">
                <template #default="{ row }">
                  <template v-if="passRate(row) !== null">
                    <span class="bar mini"><i :style="{ width: `${passRate(row)! * 100}%` }" /></span>
                    <span class="num">{{ pct(passRate(row)!) }}</span>
                  </template>
                  <span v-else class="muted">—</span>
                </template>
              </el-table-column>
            </el-table>
            <div class="muted small" style="margin-top: 8px">合规率 = 已通过 ÷（已通过 + 驳回 + 退回），只统计已有最终结论的单据。点击部门查看单据。</div>
          </div>
        </template>
      </el-tab-pane>
      <el-tab-pane label="离线评测" name="eval" lazy>
        <OfflineEval />
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; margin-bottom: 14px; }
.kpis .card + .card { margin-top: 0; }
.kpi { padding: 14px 18px; }
.k-label { color: var(--fa-text-2); font-size: 13px; }
.k-n { font-size: 26px; font-weight: 600; margin: 4px 0 2px; color: #1f2d3d; }
.unit { font-size: 13px; font-weight: 400; color: var(--fa-text-3); margin-left: 4px; }
.k-sub { font-size: 12px; color: var(--fa-text-3); }
.q { display: inline-grid; place-items: center; width: 14px; height: 14px; border-radius: 50%; background: #e4e7ed; color: #606266; font-size: 10px; cursor: help; }
.grid { display: grid; grid-template-columns: 3fr 2fr; gap: 14px; margin-bottom: 14px; }
.grid .card + .card { margin-top: 0; }
.bar-row { display: grid; grid-template-columns: 260px 1fr 40px; align-items: center; gap: 10px; padding: 5px 0; font-size: 13px; }
.bl { overflow: hidden; text-overflow: ellipsis; white-space: nowrap; color: #303133; }
.bar { height: 8px; background: #f0f2f5; border-radius: 4px; overflow: hidden; display: block; }
.bar i { display: block; height: 100%; background: #5b8ff9; border-radius: 4px; }
.bar.mini { display: inline-block; width: 70px; vertical-align: middle; margin-right: 8px; }
.bar.mini i { background: #67c23a; }
.bn { text-align: right; color: var(--fa-text-2); }
.stack { display: flex; height: 12px; border-radius: 6px; overflow: hidden; margin: 4px 0 10px; background: #f0f2f5; }
.stack i { display: block; height: 100%; }
.legend { display: flex; align-items: center; gap: 8px; font-size: 13px; padding: 3px 0; }
.legend .dot { width: 8px; height: 8px; border-radius: 2px; }
.legend .w { width: 120px; text-align: right; font-size: 12px; }
.spacer { flex: 1; }
:deep(.clickable) { cursor: pointer; }
</style>
