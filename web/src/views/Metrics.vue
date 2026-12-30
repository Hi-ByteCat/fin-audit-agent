<script setup lang="ts">
import { computed, onMounted, ref } from 'vue'
import { api, type EvolveRun } from '../api'
import LearningCurve, { type CurveSeries } from '../components/LearningCurve.vue'
import { pct } from '../utils'

const evals = ref<Record<string, any>[]>([])
const runs = ref<EvolveRun[]>([])
onMounted(async () => {
  const m = await api.metrics()
  evals.value = m.evals
  runs.value = m.evolution || []
})

// 学习曲线。颜色跟着方案走（固定顺序），不随显示哪些方案而改变
const COLORS: Record<string, string> = {
  'evolve-e2-rules-gt': '#257de0', 'evolve-e1-agent-gt': '#f47230', 'evolve-e2-noise10': '#00b894',
  'evolve-e2-noise10-nogate': '#f2a600', 'evolve-e2-noise10-nogate-noretire': '#ee7fac',
}
const metric = ref('accuracy')
const split = ref<'hidden_test' | 'test'>('hidden_test')
const METRICS: Record<string, { label: string; lower?: boolean }> = {
  accuracy: { label: '结论正确率' }, false_reject_rate: { label: '误拒率', lower: true },
  false_approve_rate: { label: '错放率', lower: true },
}
const series = computed<CurveSeries[]>(() => {
  const rs = runs.value.filter((r) => r.points.some((p) => p[split.value]))
  if (!rs.length) return []
  const base = rs[0].points.find((p) => p.x === 0)?.[split.value]?.[metric.value]
  const xs = [...new Set(rs.flatMap((r) => r.points.map((p) => p.x)))].sort((a, b) => a - b)
  const out: CurveSeries[] = rs.map((r) => ({
    key: r.tag, label: r.label, color: COLORS[r.tag] || '#606266',
    points: r.points.filter((p) => p[split.value]).map((p) => ({ x: p.x, y: p[split.value]![metric.value] as number })),
  }))
  if (base !== undefined) out.unshift({ key: 'e0', label: '不进化', color: '#909399', dashed: true, points: xs.map((x) => ({ x, y: base })) })
  return out
})
const xMax = computed(() => Math.max(...runs.value.map((r) => r.stream), 1))
const worst = (r: EvolveRun, sp: 'test' | 'hidden_test', k: string) => Math.max(...r.points.filter((p) => p[sp]).map((p) => p[sp]![k] as number))
const last = (r: EvolveRun, sp: 'test' | 'hidden_test', k: string) => r.points[r.points.length - 1][sp]?.[k] as number | undefined

// 单据识别与制度检索的离线评测结果（见 README）
const docai = [
  { label: 'OCR 文字 + 文本大模型', key: '91.4%', ground: '—' },
  { label: 'OCR 文字（带位置）+ 文本大模型', key: '97.6%', ground: '—' },
  { label: '视觉大模型', key: '99.7%', ground: '79.2%' },
  { label: '视觉大模型 + OCR 交叉校验（当前方案）', key: '99.7%', ground: '88.2%' },
]
const retrieval = [
  { label: '关键词检索', hit1: '70.8%', hit3: '81.3%' },
  { label: '语义向量检索', hit1: '91.7%', hit3: '95.8%' },
  { label: '关键词 + 语义 + 重排（当前方案）', hit1: '97.9%', hit3: '100%' },
]
</script>

<template>
  <div class="page">
    <h1 class="page-title">系统效果</h1>
    <div class="card intro">
      在 152 张测试报销单上的离线评测结果。单据、票据和企业都是合成的演示数据，每张单据都有标准答案。
      <b>错放</b>指应该驳回或退回的单据被通过了，是财务审核里代价最大的错误；<b>误拒</b>指合规的单据被驳回或退回；
      <b>转人工</b>指 AI 拿不准、交给审核员处理，不算错误。
    </div>

    <div class="card">
      <div class="card-title">审核结论</div>
      <el-table :data="evals" size="small">
        <el-table-column prop="label" label="方案" min-width="230" />
        <el-table-column label="错放率" width="90" align="right"><template #default="{ row }">{{ pct(row.written.false_approve_rate) }}</template></el-table-column>
        <el-table-column label="误拒率" width="90" align="right"><template #default="{ row }">{{ pct(row.written.false_reject_rate) }}</template></el-table-column>
        <el-table-column label="转人工" width="90" align="right"><template #default="{ row }">{{ pct(row.written.escalation_rate) }}</template></el-table-column>
        <el-table-column label="结论正确率" width="110" align="right"><template #default="{ row }"><b>{{ pct(row.written.accuracy) }}</b></template></el-table-column>
        <el-table-column label="每张耗时" width="100" align="right"><template #default="{ row }">{{ row.seconds_per_claim ? row.seconds_per_claim.toFixed(1) + ' 秒' : '—' }}</template></el-table-column>
        <el-table-column label="每张调用大模型" width="130" align="right">
          <template #default="{ row }">{{ row.llm_calls_per_claim ? `${row.llm_calls_per_claim.toFixed(1)} 次` : '不调用' }}</template>
        </el-table-column>
      </el-table>
      <ul class="notes">
        <li>只按已经写进制度的规则判断对错。系统用代码逐项核对制度，给出单据真实内容时结论与标准答案完全一致，剩下的误差都来自“看错票”。</li>
        <li>AI 的主要作用是处理“看不清”：比如票号被认错一位时，按开票日期和金额去查验平台找到正确的票，再重新核对。这让转人工从 5.9% 降到 0.7%。</li>
        <li>唯一的错放是一份缺章合同被看成了有章：盖章只能看图判断，没有文字可以对照，是目前最薄弱的环节。</li>
        <li>还有约 20% 的单据违反的是“没写进制度、但审核员都知道”的潜规则（如酒店不在出差城市），只靠成文制度会被放过；系统从人工复核中学会它们的过程见下方“从人工复核中学习”。</li>
      </ul>
    </div>

    <div v-if="runs.length" class="card">
      <div class="card-title">从人工复核中学习（自进化）</div>
      <div class="intro2">
        数据里埋了 6 条没写进制度的规矩（如酒店不在出差城市、周末招待要附情况说明）。448 张单据按时间顺序交给系统审核，
        每张都由审核员复核；系统结论被纠正时，从审核员的理由里学习。每处理 50 张，在从不参与学习的
        <b>隐藏规则测试集</b>（72 张：每条规矩 8 张违规单，外加“看起来像、其实合规”的单据）和原测试集（152 张）上测一次。
      </div>
      <div class="row filters">
        <el-radio-group v-model="split" size="small">
          <el-radio-button value="hidden_test">隐藏规则测试集</el-radio-button>
          <el-radio-button value="test">原测试集</el-radio-button>
        </el-radio-group>
        <el-radio-group v-model="metric" size="small">
          <el-radio-button v-for="(m, k) in METRICS" :key="k" :value="k">{{ m.label }}</el-radio-button>
        </el-radio-group>
      </div>
      <LearningCurve :series="series" :x-max="xMax" :y-label="METRICS[metric].label" :lower-is-better="METRICS[metric].lower" />
      <el-table :data="runs" size="small" class="runs">
        <el-table-column label="方案" min-width="200">
          <template #default="{ row }"><b>{{ row.label }}</b><div class="muted small">{{ row.desc }}</div></template>
        </el-table-column>
        <el-table-column label="被纠正次数" width="96" align="right"><template #default="{ row }">{{ row.stream_errors }}</template></el-table-column>
        <el-table-column label="经验：生效 / 下线 / 未通过" width="170" align="right">
          <template #default="{ row }">{{ row.experiences.active || 0 }} / {{ row.experiences.retired || 0 }} / {{ row.experiences.rejected || 0 }}</template>
        </el-table-column>
        <el-table-column label="最终正确率（隐藏规则 / 原测试集）" width="200" align="right">
          <template #default="{ row }">{{ pct(last(row, 'hidden_test', 'accuracy')) }} / {{ pct(last(row, 'test', 'accuracy')) }}</template>
        </el-table-column>
        <el-table-column label="过程中最高误拒率" width="130" align="right">
          <template #default="{ row }">{{ pct(Math.max(worst(row, 'hidden_test', 'false_reject_rate'), worst(row, 'test', 'false_reject_rate'))) }}</template>
        </el-table-column>
        <el-table-column label="学习用的大模型" width="130" align="right">
          <template #default="{ row }">{{ row.llm_calls ? `${row.llm_calls} 次` : '—' }}<div class="muted small">{{ (row.tokens / 1000).toFixed(0) }}k token</div></template>
        </el-table-column>
      </el-table>
      <ul class="notes">
        <li>审核员的结论都正确时，6 条规矩各只需要被纠正 1 次就学会了（前 96 张之内），之后两个测试集都没有再出错，合规的擦边单据也没有被误拒。</li>
        <li>审核员偶尔判错（应通过的单据有 10% 被按个人要求退回）时，由此提炼的错误经验大多在回放验证时就被拦下：它们会让以前已经确认通过的单据变错。漏过去的 2 条里，一条在帮倒忙两次后自动下线，另一条范围很窄，测试集里没有单据触发它。</li>
        <li>去掉回放验证后，错误经验直接生效，误拒率在 0 和 40% 之间反复波动，要靠自动下线一条条清理。</li>
        <li>改用视觉模型的识别结果测原测试集：正确率 82.2% → 93.4%，错放率 20.2% → 1.1%，误拒率保持 0，剩下的是识别不确定导致的转人工。</li>
        <li>这里的单据内容用的是真实值，用来单独衡量“学没学会”；回放验证只用规则重跑，不调用大模型，所以学习本身成本很低。</li>
      </ul>
    </div>

    <div class="grid2">
      <div class="card">
        <div class="card-title">票据识别（619 张测试票据）</div>
        <el-table :data="docai" size="small">
          <el-table-column prop="label" label="方案" min-width="200" />
          <el-table-column prop="key" label="关键内容识别正确率" width="150" align="right" />
          <el-table-column prop="ground" label="位置框准确率" width="110" align="right" />
        </el-table>
        <div class="muted small">关键内容指票号、日期、金额、抬头、税号等审核要用的字段。位置框用于在原图上标出证据。</div>
      </div>
      <div class="card">
        <div class="card-title">制度查找（48 个审核员口吻的问题）</div>
        <el-table :data="retrieval" size="small">
          <el-table-column prop="label" label="方案" min-width="200" />
          <el-table-column prop="hit1" label="第一条就对" width="100" align="right" />
          <el-table-column prop="hit3" label="前三条有" width="100" align="right" />
        </el-table>
        <div class="muted small">问题刻意避开制度原文措辞，例如“发票开出来半年多了还能报吗”。</div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.intro { line-height: 1.8; color: var(--fa-text-2); }
.notes { margin: 12px 0 0; padding-left: 20px; line-height: 1.9; color: var(--fa-text-2); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }
.grid2 .card + .card { margin-top: 0; }
.small { font-size: 12px; margin-top: 8px; }
.intro2 { color: #606266; line-height: 1.7; margin-bottom: 10px; }
.filters { gap: 12px; margin-bottom: 8px; }
.runs { margin-top: 12px; }
</style>
