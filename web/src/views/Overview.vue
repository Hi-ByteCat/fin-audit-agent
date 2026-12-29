<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { STATUS_TYPE, pct } from '../utils'

const router = useRouter()
const data = ref<Record<string, any> | null>(null)
const loading = ref(true)

async function load() {
  loading.value = true
  try { data.value = await api.overview() } catch (e) { ElMessage.error((e as Error).message) } finally { loading.value = false }
}
onMounted(load)

const evals = computed(() => Object.entries((data.value?.evals || {}) as Record<string, any>).map(([tag, v]) => ({ tag, ...v })))

async function resetAll() {
  await ElMessageBox.confirm('丢弃演示环境中的全部审核结果和人工复核记录，恢复到初始数据。确定吗？', '重置演示环境', { type: 'warning' })
  await api.resetAll()
  ElMessage.success('已重置')
  load()
}
</script>

<template>
  <div class="page" v-loading="loading">
    <template v-if="data">
      <div class="row" style="margin-bottom: 16px">
        <h1 class="page-title" style="margin: 0">概览</h1>
        <span class="spacer" />
        <el-button size="small" @click="resetAll">重置演示环境</el-button>
      </div>

      <div class="stats">
        <div class="card stat clickable" @click="router.push('/claims')">
          <div class="muted">可审核单据</div>
          <div class="big num">{{ data.reviewable }}</div>
          <div class="muted small">即测试集；共 {{ data.claims }} 张，附件已解析的才能审核</div>
        </div>
        <div class="card stat clickable" @click="router.push('/claims?status=submitted')">
          <div class="muted">待审核</div>
          <div class="big num">{{ data.by_status.find((s: any) => s.status === 'submitted')?.count || 0 }}</div>
          <div class="muted small">演示中审核过的单据可以重置后重审</div>
        </div>
        <div class="card stat clickable" @click="router.push('/claims?status=pending_human')">
          <div class="muted">待人工复核</div>
          <div class="big num">{{ data.by_status.find((s: any) => s.status === 'pending_human')?.count || 0 }}</div>
          <div class="muted small">Agent 无法确认时转人工，不猜</div>
        </div>
        <div class="card stat">
          <div class="muted">审核 / 人工复核记录</div>
          <div class="big num">{{ data.reviews }} / {{ data.human_reviews }}</div>
          <div class="muted small">人工复核意见是第 5 阶段自进化的数据来源</div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <div class="card-title">单据状态 <span class="muted" style="font-weight: 400; font-size: 12px">可审核的单据</span></div>
          <div class="row">
            <el-tag v-for="s in data.by_status" :key="s.status" :type="STATUS_TYPE[s.status]" class="clickable"
                    @click="router.push(`/claims?status=${s.status}`)">{{ s.label }} {{ s.count }}</el-tag>
          </div>
          <div class="card-title" style="margin-top: 16px">单据类型</div>
          <div class="row">
            <el-tag v-for="s in data.by_subtype" :key="s.subtype" effect="plain" class="clickable"
                    @click="router.push(`/claims?subtype=${s.subtype}`)">{{ s.label }} {{ s.count }}</el-tag>
          </div>
        </div>
        <div class="card">
          <div class="card-title">审核流程</div>
          <ol class="flow">
            <li><b>材料解析</b>：视觉模型读出字段和位置，与 OCR 交叉校验，给出置信度</li>
            <li><b>规则核验</b>：25 项成文规则确定性核验；依赖的字段不可信时记“无法确认”</li>
            <li><b>交叉核验</b>：大模型用查验系统等工具核实“无法确认”的项</li>
            <li><b>制度检索</b>：为每个问题取回条款原文（BM25 + 向量 + 重排）</li>
            <li><b>决策</b>：大模型给出结论和理由；审核动作带硬约束，经状态机写入</li>
          </ol>
        </div>
      </div>

      <div class="card">
        <div class="card-title">离线评测（测试集 152 张）<span class="muted" style="font-weight: 400; font-size: 13px">成文规则口径；转人工不算误拒</span></div>
        <el-table :data="evals" size="small">
          <el-table-column prop="label" label="配置" min-width="200" />
          <el-table-column label="错放率" width="90" align="right"><template #default="{ row }">{{ pct(row.written.false_approve_rate) }}</template></el-table-column>
          <el-table-column label="误拒率" width="90" align="right"><template #default="{ row }">{{ pct(row.written.false_reject_rate) }}</template></el-table-column>
          <el-table-column label="转人工" width="90" align="right"><template #default="{ row }">{{ pct(row.written.escalation_rate) }}</template></el-table-column>
          <el-table-column label="准确率" width="90" align="right"><template #default="{ row }"><b>{{ pct(row.written.accuracy) }}</b></template></el-table-column>
          <el-table-column label="全部规则：错放率" width="140" align="right"><template #default="{ row }">{{ pct(row.all.false_approve_rate) }}</template></el-table-column>
          <el-table-column label="大模型调用 / token（每张）" width="200" align="right">
            <template #default="{ row }">{{ row.llm_calls_per_claim ? `${row.llm_calls_per_claim.toFixed(1)} 次 / ${(row.tokens_per_claim / 1000).toFixed(1)}k` : '—' }}</template>
          </el-table-column>
        </el-table>
        <div class="muted small" style="margin-top: 8px">“全部规则”口径还包括 6 条尚未写进制度的隐藏规则，约 20% 的错放来自这里，留给第 5 阶段的自进化。</div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 16px; }
.stat .big { font-size: 30px; font-weight: 600; margin: 6px 0 2px; }
.small { font-size: 12px; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
.grid2 .card + .card, .stats .card + .card { margin-top: 0; }
.flow { margin: 0; padding-left: 20px; line-height: 2; color: var(--fa-text-2); }
</style>
