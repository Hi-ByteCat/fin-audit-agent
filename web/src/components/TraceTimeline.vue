<script setup lang="ts">
// Agent 审核过程：阶段、工具调用（参数与结果）、模型发言。审核进行中时实时追加。
import { computed } from 'vue'
import type { TraceEvent } from '../api'
import { DECISION_LABEL } from '../utils'

const props = defineProps<{ events: TraceEvent[]; running?: boolean }>()

const TOOL_LABEL: Record<string, string> = {
  find_invoice_candidates: '按日期和金额查找候选发票',
  recheck_invoice: '用查验系统核实票号',
  recheck_seller: '核实销售方税号',
  get_attachment: '查看附件',
  finish: '交叉核验结束',
  verify_invoice: '发票查验',
  check_reimbursed: '查询是否已报销',
  get_employee: '查询员工',
  get_budget: '查询预算',
  get_contract: '查询合同',
  search_policy: '检索制度',
  approve: '结论：通过',
  reject: '结论：驳回',
  request_materials: '结论：退回补充材料',
  escalate: '结论：转人工复核',
}
const ACTIONS = new Set(['approve', 'reject', 'request_materials', 'escalate'])

const rows = computed(() => props.events.filter((e) => !(e.type === 'text' && !e.content)))

function stageText(e: TraceEvent) {
  if (e.name === 'parse_done') return `材料解析完成：${e.attachments} 个附件`
  if (e.name === 'rules_done') return `规则核验完成：${e.total} 项，不通过 ${e.failed}，无法确认 ${e.uncertain}`
  if (e.name === 'policy_done') return `制度检索完成：${(e.clauses as string[]).join('、')}`
  if (e.name === 'decided') return `得出结论：${DECISION_LABEL[e.decision as string] || e.decision}`
  return e.label as string
}
function color(e: TraceEvent) {
  if (e.type === 'error') return '#f56c6c'
  if (e.type === 'done') return '#67c23a'
  if (e.type === 'tool' && ACTIONS.has(e.name as string)) return e.name === 'approve' ? '#67c23a' : e.name === 'reject' ? '#f56c6c' : '#e6a23c'
  if (e.type === 'tool') return '#409eff'
  return '#c0c4cc'
}
function blocked(e: TraceEvent) {
  const r = e.result as Record<string, unknown> | undefined
  return r && r.ok === false
}
const fmt = (x: unknown) => JSON.stringify(x, null, 1)
</script>

<template>
  <el-timeline class="tl">
    <el-timeline-item v-for="(e, i) in rows" :key="i" :color="color(e)" :hollow="e.type === 'stage'">
      <template v-if="e.type === 'stage'">
        <span class="stage">{{ stageText(e) }}</span>
      </template>
      <template v-else-if="e.type === 'tool'">
        <div class="row">
          <b>{{ TOOL_LABEL[e.name as string] || e.name }}</b>
          <span class="mono muted">{{ e.name }}</span>
          <el-tag v-if="blocked(e)" type="danger" size="small" effect="plain">被约束拦下</el-tag>
        </div>
        <div v-if="e.args && (e.args as any).reason" class="reason">{{ (e.args as any).reason }}</div>
        <el-collapse class="io">
          <el-collapse-item title="参数与返回">
            <div class="muted">参数</div>
            <pre class="mono">{{ fmt(e.args) }}</pre>
            <div class="muted">返回</div>
            <pre class="mono">{{ fmt(e.result) }}</pre>
          </el-collapse-item>
        </el-collapse>
      </template>
      <template v-else-if="e.type === 'text'">
        <div class="say">{{ e.content }}</div>
      </template>
      <template v-else-if="e.type === 'done'">
        <b>审核完成</b>，用时 {{ (e.seconds as number).toFixed(1) }} 秒
      </template>
      <template v-else-if="e.type === 'error'">
        <b style="color: #f56c6c">审核失败</b>：{{ e.message }}
      </template>
    </el-timeline-item>
    <el-timeline-item v-if="running" color="#409eff">
      <span class="muted">进行中…</span>
    </el-timeline-item>
  </el-timeline>
</template>

<style scoped>
.tl { padding-left: 2px; }
.stage { color: var(--fa-text-2); }
.reason { margin-top: 6px; line-height: 1.6; background: #f5f7fa; border-radius: 6px; padding: 8px 10px; }
.say { color: var(--fa-text-2); font-style: italic; line-height: 1.6; }
.io { margin-top: 4px; border: none; }
.io :deep(.el-collapse-item__header) { height: 28px; font-size: 12px; color: var(--fa-text-3); border: none; background: transparent; }
.io :deep(.el-collapse-item__wrap) { border: none; background: transparent; }
.io :deep(.el-collapse-item__content) { padding-bottom: 4px; }
pre { margin: 2px 0 6px; white-space: pre-wrap; word-break: break-all; background: #f5f7fa; padding: 6px 8px; border-radius: 4px; max-height: 240px; overflow: auto; }
</style>
