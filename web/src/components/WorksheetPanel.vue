<script setup lang="ts">
// 审核要点：不符合 / 待确认的项在前，点“看原票”定位到附件上的字段。
import { computed, ref } from 'vue'
import type { CheckItem, Evidence, Worksheet } from '../api'
import { CHECK_TYPE, tech } from '../utils'

const props = defineProps<{ ws: Worksheet }>()
const emit = defineEmits<{ (e: 'locate', ev: Evidence): void }>()
const showPass = ref(false)
const showNotes = ref(false)

const ORDER: Record<string, number> = { fail: 0, uncertain: 1, pass: 2 }
const items = computed(() =>
  [...props.ws.items].sort((a, b) => ORDER[a.status] - ORDER[b.status] || Number(!!b.highlight) - Number(!!a.highlight)),
)
const open = computed(() => items.value.filter((i) => i.status !== 'pass' || i.highlight))
const passed = computed(() => items.value.filter((i) => i.status === 'pass' && !i.highlight))
const passedGroups = computed(() => {
  const m = new Map<string, number>()
  for (const i of passed.value) m.set(i.title_zh, (m.get(i.title_zh) || 0) + 1)
  return [...m].map(([t, n]) => (n > 1 ? `${t}（${n} 张）` : t))
})
const counts = computed(() => ({
  fail: props.ws.items.filter((i) => i.status === 'fail').length,
  uncertain: props.ws.items.filter((i) => i.status === 'uncertain').length,
  pass: props.ws.items.filter((i) => i.status === 'pass').length,
}))
const consequence = (i: CheckItem) => (i.action === 'reject' ? '不符合时应驳回' : '不符合时应退回补充材料')
const srcLabel = (i: CheckItem) =>
  i.source === 'rule' ? '系统按制度核对' : i.source === 'rule+tool' ? 'AI 用查验平台核实后重新核对' : i.source === 'llm' ? 'AI 根据附件内容发现' : i.source === 'experience' ? '按复核经验核对' : i.source
</script>

<template>
  <div>
    <div class="row summary">
      <span class="sum fail">不符合 <b>{{ counts.fail }}</b></span>
      <span class="sum unc">待确认 <b>{{ counts.uncertain }}</b></span>
      <span class="sum ok">符合 <b>{{ counts.pass }}</b></span>
      <span class="spacer" />
      <el-switch v-model="showPass" size="small" active-text="展开符合的项" />
    </div>
    <div v-if="ws.notes_zh?.length" class="notes clickable" @click="showNotes = !showNotes">
      <div class="row"><span>AI 核实过识别不确定的内容</span><span class="spacer" /><span class="muted">{{ showNotes ? '收起 ▴' : '看说明 ▾' }}</span></div>
      <div v-if="showNotes" class="notes-body"><p v-for="n in ws.notes_zh" :key="n">{{ n }}</p></div>
    </div>
    <div v-for="i in showPass ? items : open" :key="i.code + i.detail" class="item" :class="`s-${i.status}`">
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
    <div v-if="!showPass && passed.length" class="passed">
      <div class="muted">另有 {{ passed.length }} 项符合</div>
      <div class="chips"><span v-for="g in passedGroups" :key="g" class="chip">✓ {{ g }}</span></div>
    </div>
  </div>
</template>

<style scoped>
.summary { margin-bottom: 10px; gap: 16px; }
.sum { font-size: 13px; color: var(--fa-text-2); }
.sum b { font-size: 16px; margin-left: 2px; }
.sum.fail b { color: #f56c6c; }
.sum.unc b { color: #e6a23c; }
.sum.ok b { color: #67c23a; }
.notes { background: #f4f8fd; border-radius: 6px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; color: var(--fa-text-2); }
.notes-body { margin-top: 6px; line-height: 1.8; }
.notes-body p { margin: 0 0 6px; }
.item { border: 1px solid var(--fa-border); border-left: 4px solid #67c23a; border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; }
.item.s-fail { border-left-color: #f56c6c; background: #fef6f6; }
.item.s-uncertain { border-left-color: #e6a23c; background: #fdf9f2; }
.head { gap: 8px; }
.ref { font-size: 12px; color: var(--fa-text-3); border-bottom: 1px dashed #c0c4cc; cursor: help; }
.detail { margin: 6px 0 2px; color: var(--fa-text-2); line-height: 1.7; }
.foot { gap: 6px; font-size: 12px; }
.passed { font-size: 13px; margin-top: 10px; }
.chips { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 8px; }
.chip { font-size: 12px; color: #529b2e; background: #f0f9eb; border-radius: 4px; padding: 2px 8px; line-height: 20px; }
</style>
