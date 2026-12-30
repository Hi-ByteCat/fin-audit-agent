<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { api } from '../api'
import { pct } from '../utils'

const evals = ref<Record<string, any>[]>([])
onMounted(async () => { evals.value = (await api.metrics()).evals })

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
        <li>还有约 20% 的单据违反的是“没写进制度、但审核员都知道”的潜规则（如酒店不在出差城市），目前会被放过。下一步让系统从人工复核意见中学习这些规则。</li>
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
</style>
