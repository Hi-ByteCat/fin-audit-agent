<script setup lang="ts">
// 核对结果：分成四组，每组一个状态灯和一句话；有问题的组默认展开，点“看原票”定位到附件上的字段。
import { computed, ref } from 'vue'
import type { CheckItem, Evidence, Worksheet } from '../api'
import { CHECK_TYPE, tech } from '../utils'

const props = defineProps<{ ws: Worksheet }>()
const emit = defineEmits<{ (e: 'locate', ev: Evidence): void }>()
const GROUPS = ['材料与审批手续', '票据真实有效', '费用标准与预算', '重复与其他风险']
const showNotes = ref(false)

const ORDER: Record<string, number> = { fail: 0, uncertain: 1, pass: 2 }
const groups = computed(() =>
  GROUPS.map((name) => {
    const items = props.ws.items.filter((i) => (i.group || GROUPS[3]) === name)
      .sort((a, b) => ORDER[a.status] - ORDER[b.status] || Number(!!b.highlight) - Number(!!a.highlight))
    const fail = items.filter((i) => i.status === 'fail')
    const unc = items.filter((i) => i.status === 'uncertain')
    const status = !items.length ? 'na' : fail.length ? 'fail' : unc.length ? 'uncertain' : 'pass'
    const names = (xs: CheckItem[]) => [...new Set(xs.map((i) => i.title_zh))].join('、')
    const summary = !items.length ? '本单不涉及'
      : fail.length ? `不符合：${names(fail)}${unc.length ? `；待确认：${names(unc)}` : ''}`
      : unc.length ? `待确认：${names(unc)}` : `${items.length} 项全部符合`
    const open = items.filter((i) => i.status !== 'pass' || i.highlight)
    const passed = items.filter((i) => i.status === 'pass' && !i.highlight)
    const chips = [...passed.reduce((m, i) => m.set(i.title_zh, (m.get(i.title_zh) || 0) + 1), new Map<string, number>())]
      .map(([t, n]) => (n > 1 ? `${t}（${n} 张）` : t))
    return { name, items, status, summary, open, chips }
  }),
)
const expanded = ref<Set<string>>(new Set(groups.value.filter((g) => g.status === 'fail' || g.status === 'uncertain').map((g) => g.name)))
function toggle(name: string) {
  const s = new Set(expanded.value)
  if (s.has(name)) s.delete(name)
  else s.add(name)
  expanded.value = s
}
const consequence = (i: CheckItem) => (i.action === 'reject' ? '不符合时应驳回' : '不符合时应退回补充材料')
const srcLabel = (i: CheckItem) =>
  i.source === 'rule' ? '按制度核对' : i.source === 'rule+tool' ? '经发票查验平台核实后重新核对'
    : i.source === 'llm' ? '根据附件内容补充发现' : i.source === 'experience' ? '按复核经验核对' : i.source
</script>

<template>
  <div>
    <div v-if="ws.notes_zh?.length" class="notes clickable" @click="showNotes = !showNotes">
      <div class="row"><span>有票据看不清，系统已经去发票查验平台核实过</span><span class="spacer" /><span class="muted">{{ showNotes ? '收起 ▴' : '看说明 ▾' }}</span></div>
      <div v-if="showNotes" class="notes-body"><p v-for="n in ws.notes_zh" :key="n">{{ n }}</p></div>
    </div>

    <div v-for="g in groups" :key="g.name" class="group" :class="[`s-${g.status}`, { on: expanded.has(g.name) }]">
      <div class="g-head" :class="{ clickable: g.items.length }" @click="g.items.length && toggle(g.name)">
        <span class="dot" />
        <span class="g-name">{{ g.name }}</span>
        <span class="g-sum">{{ g.summary }}</span>
        <span class="spacer" />
        <span v-if="g.items.length" class="muted small">{{ expanded.has(g.name) ? '收起 ▴' : `查看 ${g.items.length} 项 ▾` }}</span>
      </div>
      <div v-if="expanded.has(g.name)" class="g-body">
        <div v-for="i in g.open" :key="i.code + i.detail" class="item" :class="`s-${i.status}`">
          <div class="row head">
            <el-tag :type="CHECK_TYPE[i.status]" size="small" effect="dark">{{ i.status_zh }}</el-tag>
            <b>{{ i.title_zh }}</b>
            <el-tag v-if="i.highlight && i.status === 'pass'" size="small" type="primary" effect="plain">已核实</el-tag>
            <span class="spacer" />
            <el-tooltip :content="ws.policies[i.ref] || '制度条款 ' + i.ref" placement="left" :show-after="200">
              <span class="ref">依据 {{ i.ref }}</span>
            </el-tooltip>
          </div>
          <div class="detail">{{ i.detail_zh }}</div>
          <div class="row foot">
            <span class="muted">{{ srcLabel(i) }}<template v-if="i.status !== 'pass'"> · {{ consequence(i) }}</template></span>
            <span v-if="tech" class="mono muted">{{ i.code }}</span>
            <span class="spacer" />
            <template v-for="(e, k) in i.evidence.filter((x) => x.field).slice(0, 4)" :key="k">
              <el-button size="small" text type="primary" @click="emit('locate', e)">
                看原票：{{ e.field_label }}<template v-if="tech && e.conf_zh">（{{ e.conf_zh }}）</template>
              </el-button>
            </template>
          </div>
        </div>
        <div v-if="g.chips.length" class="chips"><span v-for="t in g.chips" :key="t" class="chip">✓ {{ t }}</span></div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.notes { background: #f4f8fd; border-radius: 6px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; color: var(--fa-text-2); }
.notes-body { margin-top: 6px; line-height: 1.8; }
.notes-body p { margin: 0 0 6px; }
.group { border: 1px solid var(--fa-border); border-radius: 8px; margin-bottom: 8px; }
.g-head { display: flex; align-items: center; gap: 10px; padding: 11px 14px; }
.g-head.clickable:hover { background: #fafbfc; }
.dot { flex: none; width: 10px; height: 10px; border-radius: 50%; background: #c0c4cc; }
.s-pass .dot { background: #67c23a; }
.s-fail .dot { background: #f56c6c; }
.s-uncertain .dot { background: #e6a23c; }
.g-name { flex: none; font-weight: 600; width: 110px; }
.g-sum { color: var(--fa-text-2); font-size: 13px; }
.s-fail .g-sum { color: #c45656; }
.s-uncertain .g-sum { color: #b88230; }
.s-na .g-name, .s-na .g-sum { color: var(--fa-text-3); font-weight: 400; }
.g-body { padding: 0 14px 12px; }
.item { border: 1px solid var(--fa-border); border-left: 4px solid #67c23a; border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; }
.item.s-fail { border-left-color: #f56c6c; background: #fef6f6; }
.item.s-uncertain { border-left-color: #e6a23c; background: #fdf9f2; }
.head { gap: 8px; }
.ref { font-size: 12px; color: var(--fa-text-3); border-bottom: 1px dashed #c0c4cc; cursor: help; }
.detail { margin: 6px 0 2px; color: var(--fa-text-2); line-height: 1.7; }
.foot { gap: 6px; font-size: 12px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; }
.chip { font-size: 12px; color: #529b2e; background: #f0f9eb; border-radius: 4px; padding: 2px 8px; line-height: 20px; }
</style>
