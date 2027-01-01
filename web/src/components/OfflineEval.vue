<script setup lang="ts">
// 离线评测：测试集上的正确率、消融对比、学习曲线（只读评测输出文件）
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

// 页面顶部的重点数字
const full = computed(() => evals.value[evals.value.length - 1])
const clean = computed(() => runs.value.find((r) => r.tag === 'evolve-e2-rules-gt'))
const noisy = computed(() => runs.value.find((r) => r.tag === 'evolve-e2-noise10'))
const openNotes = ref<string[]>([])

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
  <div>
    <div class="muted intro">在 152 张带标准答案的测试单上离线跑出的结果，用来比较不同方案；不随日常审核变化。</div>
    <div class="kpis">
      <div class="card kpi" v-if="full">
        <div class="k-label">结论正确率 <el-tooltip content="初审建议与标准答案一致的比例"><span class="q">?</span></el-tooltip></div>
        <div class="k-big">{{ pct(full.written.accuracy) }}</div>
        <div class="k-sub">智能初审，152 张测试单</div>
      </div>
      <div class="card kpi" v-if="full">
        <div class="k-label">错放率 <el-tooltip content="应该驳回或退回的单据中，被建议通过的比例。财务审核里代价最大的错误"><span class="q">?</span></el-tooltip></div>
        <div class="k-big">{{ pct(full.written.false_approve_rate) }}</div>
        <div class="k-sub">该退没退的单据，代价最大的错误</div>
      </div>
      <div class="card kpi" v-if="full">
        <div class="k-label">转人工 <el-tooltip content="系统拿不准、交给审核员判断的比例，不算错误"><span class="q">?</span></el-tooltip></div>
        <div class="k-big">{{ pct(full.written.escalation_rate) }}</div>
        <div class="k-sub">只按规则核对时为 5.9%</div>
      </div>
      <div class="card kpi accent" v-if="clean">
        <div class="k-label">没写进制度的规矩</div>
        <div class="k-big">{{ pct(clean.points[0].hidden_test?.accuracy) }} <span class="arrow">→</span> {{ pct(last(clean, 'hidden_test', 'accuracy')) }}</div>
        <div class="k-sub">从人工复核中学会 6 条，每条纠正 1 次</div>
      </div>
    </div>

    <div class="card">
      <div class="card-title">审核结论 <span class="sub">只按已写进制度的规则判对错</span></div>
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
      <div class="takeaways">
        <div class="tk"><b>规则核对零误差</b><span>给出单据真实内容时，结论与标准答案完全一致；误差都来自“看错票”</span></div>
        <div class="tk"><b>大模型负责“看不清”</b><span>票号认错一位时去查验平台找到正确的票，转人工从 5.9% 降到 0.7%</span></div>
        <div class="tk"><b>最薄弱：盖章</b><span>唯一的错放是缺章合同被看成有章，盖章只能看图判断</span></div>
      </div>
      <el-collapse v-model="openNotes" class="more">
        <el-collapse-item title="名词解释" name="terms">
          <p>评测在 152 张测试报销单上进行，单据、票据和企业都是合成的演示数据，每张都有标准答案。</p>
          <p><b>错放</b>：应该驳回或退回的单据被通过了。<b>误拒</b>：合规的单据被驳回或退回。<b>转人工</b>：系统拿不准、交给审核员处理，不算错误。</p>
          <p>另有约 20% 的单据违反的是没写进制度的规矩，只靠成文制度会被放过，见下方“从人工复核中学习”。</p>
        </el-collapse-item>
      </el-collapse>
    </div>

    <div v-if="runs.length" class="card">
      <div class="card-title">从人工复核中学习 <span class="sub">系统结论被审核员纠正时，从理由里提炼经验，验证后才生效</span></div>
      <div class="takeaways" v-if="clean && noisy">
        <div class="tk"><b>纠正 1 次就学会</b><span>6 条规矩全部在前 96 张单据内学会，之后两个测试集都没有再出错</span></div>
        <div class="tk"><b>能挡住错误纠正</b><span>审核员 10% 判错时，{{ noisy.experiences.rejected || 0 }} 条错误经验在回放验证时被拦下，最终仍是 {{ pct(last(noisy, 'hidden_test', 'accuracy')) }}</span></div>
        <div class="tk"><b>两道关缺一不可</b><span>去掉回放验证，误拒率最高到 42.9%；再去掉自动下线，正确率跌到 71%</span></div>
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
        <el-table-column label="最终正确率（隐藏规则 / 原测试集）" width="240" align="right">
          <template #default="{ row }">{{ pct(last(row, 'hidden_test', 'accuracy')) }} / {{ pct(last(row, 'test', 'accuracy')) }}</template>
        </el-table-column>
        <el-table-column label="过程中最高误拒率" width="130" align="right">
          <template #default="{ row }">{{ pct(Math.max(worst(row, 'hidden_test', 'false_reject_rate'), worst(row, 'test', 'false_reject_rate'))) }}</template>
        </el-table-column>
        <el-table-column label="学习用的大模型" width="130" align="right">
          <template #default="{ row }">{{ row.llm_calls ? `${row.llm_calls} 次` : '—' }}<div class="muted small">{{ (row.tokens / 1000).toFixed(0) }}k token</div></template>
        </el-table-column>
      </el-table>
      <el-collapse v-model="openNotes" class="more">
        <el-collapse-item title="实验怎么做的" name="how">
          <p>数据里埋了 6 条没写进制度的规矩（如酒店不在出差城市、周末招待要附情况说明）。448 张单据按时间顺序交给系统审核，每张都由审核员复核；系统结论被纠正时，从审核员的理由里学习。</p>
          <p>每处理 50 张，在从不参与学习的<b>隐藏规则测试集</b>（72 张：每条规矩 8 张违规单，外加“看起来像、其实合规”的单据）和原测试集（152 张）上测一次。</p>
        </el-collapse-item>
        <el-collapse-item title="结果细节" name="detail">
      <ul class="notes">
        <li>审核员的结论都正确时，6 条规矩各只需要被纠正 1 次就学会了（前 96 张之内），之后两个测试集都没有再出错，合规的擦边单据也没有被误拒。</li>
        <li>审核员偶尔判错（应通过的单据有 10% 被按个人要求退回）时，由此提炼的错误经验大多在回放验证时就被拦下：它们会让以前已经确认通过的单据变错。漏过去的 2 条里，一条在帮倒忙两次后自动下线，另一条范围很窄，测试集里没有单据触发它。</li>
        <li>去掉回放验证后，错误经验直接生效，误拒率在 0 和 40% 之间反复波动，要靠自动下线一条条清理。</li>
        <li>改用视觉模型的识别结果测原测试集：正确率 82.2% → 93.4%，错放率 20.2% → 1.1%，误拒率保持 0，剩下的是识别不确定导致的转人工。</li>
        <li>这里的单据内容用的是真实值，用来单独衡量“学没学会”；回放验证只用规则重跑，不调用大模型，所以学习本身成本很低。</li>
      </ul>
        </el-collapse-item>
      </el-collapse>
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
.intro { font-size: 13px; margin-bottom: 12px; }
.kpis { display: grid; grid-template-columns: repeat(4, 1fr); gap: 16px; margin-bottom: 16px; }
.kpis .card + .card { margin-top: 0; }
.kpi .k-label { color: var(--fa-text-2); font-size: 13px; }
.kpi .k-big { font-size: 30px; font-weight: 600; margin: 6px 0 4px; color: #1f2d3d; }
.kpi .k-sub { font-size: 12px; color: var(--fa-text-3); }
.kpi.accent { border-color: #b3d8ff; background: linear-gradient(135deg, #f4f9ff, #fff); }
.kpi.accent .k-big { color: #257de0; }
.q { display: inline-grid; place-items: center; width: 15px; height: 15px; border-radius: 50%; border: 1px solid #c0c4cc;
  font-size: 10px; color: var(--fa-text-3); cursor: help; margin-left: 2px; }
.arrow { color: var(--fa-text-3); font-weight: 400; font-size: 22px; }
.sub { font-weight: 400; font-size: 12px; color: var(--fa-text-3); margin-left: 8px; }
.takeaways { display: grid; grid-template-columns: repeat(3, 1fr); gap: 12px; margin: 14px 0 4px; }
.tk { background: #f7f9fc; border-radius: 6px; padding: 10px 14px; display: flex; flex-direction: column; gap: 4px; }
.tk b { font-size: 14px; color: #1f2d3d; }
.tk span { font-size: 13px; color: var(--fa-text-2); line-height: 1.6; }
.more { margin-top: 10px; border-top: none; }
.more p { margin: 0 0 6px; line-height: 1.8; color: var(--fa-text-2); }
.notes { margin: 0; padding-left: 20px; line-height: 1.9; color: var(--fa-text-2); }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-top: 16px; }
.grid2 .card + .card { margin-top: 0; }
.small { font-size: 12px; margin-top: 8px; }
.filters { gap: 12px; margin: 14px 0 8px; }
.runs { margin-top: 12px; }
</style>
