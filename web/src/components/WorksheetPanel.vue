<script setup lang="ts">
// 审核工作底稿：未通过 / 无法确认的核验项在前，点证据定位到附件上的字段。
import { computed, ref } from 'vue'
import type { CheckItem, Evidence, Worksheet } from '../api'
import { CHECK_LABEL, CONF_LABEL } from '../utils'

const props = defineProps<{ ws: Worksheet; fieldLabel?: (attNo: string, field: string) => string }>()
const emit = defineEmits<{ (e: 'locate', ev: Evidence): void }>()
const showPass = ref(false)

const ORDER: Record<string, number> = { fail: 0, uncertain: 1, pass: 2 }
const items = computed(() =>
  [...props.ws.items].sort((a, b) => ORDER[a.status] - ORDER[b.status] || Number(!!b.highlight) - Number(!!a.highlight)),
)
const open = computed(() => items.value.filter((i) => i.status !== 'pass' || i.highlight))
const passed = computed(() => items.value.filter((i) => i.status === 'pass' && !i.highlight))
const passedGroups = computed(() => {
  const m = new Map<string, number>()
  for (const i of passed.value) m.set(i.title, (m.get(i.title) || 0) + 1)
  return [...m].map(([t, n]) => (n > 1 ? `${t} ×${n}` : t))
})
const counts = computed(() => ({
  fail: props.ws.items.filter((i) => i.status === 'fail').length,
  uncertain: props.ws.items.filter((i) => i.status === 'uncertain').length,
  pass: props.ws.items.filter((i) => i.status === 'pass').length,
}))
const actionLabel = (a: string) => (a === 'reject' ? '不通过则驳回' : '不通过则退回补材料')
const srcLabel = (i: CheckItem) =>
  i.source === 'rule' ? '规则' : i.source === 'rule+tool' ? '规则 + 工具核实' : i.source === 'llm' ? '大模型' : i.source
const tagType = (s: string) => (s === 'fail' ? 'danger' : s === 'uncertain' ? 'warning' : 'success')
</script>

<template>
  <div>
    <div class="row summary">
      <el-tag type="danger" effect="plain">不通过 {{ counts.fail }}</el-tag>
      <el-tag type="warning" effect="plain">无法确认 {{ counts.uncertain }}</el-tag>
      <el-tag type="success" effect="plain">通过 {{ counts.pass }}</el-tag>
      <span class="spacer" />
      <el-switch v-model="showPass" size="small" active-text="显示全部通过项" />
    </div>
    <div v-if="ws.notes.length" class="notes">
      <div v-for="n in ws.notes" :key="n" class="muted">· {{ n }}</div>
    </div>
    <div v-for="i in showPass ? items : open" :key="i.code" class="item" :class="`s-${i.status}`">
      <div class="row head">
        <el-tag :type="tagType(i.status)" size="small">{{ CHECK_LABEL[i.status] }}</el-tag>
        <b>{{ i.title }}</b>
        <el-tag v-if="i.highlight && i.status === 'pass'" size="small" type="primary" effect="plain">重点核验</el-tag>
        <span class="spacer" />
        <el-tooltip :content="ws.policies[i.ref] || '（未检索该条款）'" placement="left" :disabled="!ws.policies[i.ref]">
          <el-tag size="small" effect="plain" class="clickable">{{ i.ref }}</el-tag>
        </el-tooltip>
      </div>
      <div class="detail">{{ i.detail }}</div>
      <div class="row foot">
        <span class="muted mono">{{ i.code }}</span>
        <span class="muted">· {{ srcLabel(i) }}</span>
        <span v-if="i.status !== 'pass'" class="muted">· {{ actionLabel(i.action) }}</span>
        <span class="spacer" />
        <template v-for="(e, k) in i.evidence.slice(0, 6)" :key="k">
          <el-tag size="small" class="clickable ev" :type="e.conf === 'low' || e.conf === 'missing' ? 'warning' : 'info'"
                  @click="emit('locate', e)">
            {{ e.att_no }}<template v-if="e.field"> · {{ fieldLabel ? fieldLabel(e.att_no, e.field) : e.field }}</template><template v-if="e.value"> = {{ e.value }}</template>
            <template v-if="e.conf && e.conf !== 'high'">（{{ CONF_LABEL[e.conf] || e.conf }}）</template>
          </el-tag>
        </template>
      </div>
    </div>
    <div v-if="!showPass && passed.length" class="muted passed">
      其余 {{ passed.length }} 项通过：{{ passedGroups.join('、') }}
    </div>
  </div>
</template>

<style scoped>
.summary { margin-bottom: 10px; }
.notes { background: #fdf6ec; border-radius: 6px; padding: 8px 12px; margin-bottom: 10px; font-size: 13px; }
.item { border: 1px solid var(--fa-border); border-left: 4px solid #67c23a; border-radius: 6px; padding: 10px 12px; margin-bottom: 8px; }
.item.s-fail { border-left-color: #f56c6c; background: #fef0f0; }
.item.s-uncertain { border-left-color: #e6a23c; background: #fdf6ec; }
.head { gap: 8px; }
.detail { margin: 6px 0; color: var(--fa-text-2); line-height: 1.6; }
.foot { gap: 6px; font-size: 12px; }
.ev { max-width: 100%; white-space: normal; height: auto; line-height: 1.5; padding: 2px 8px; }
.passed { font-size: 13px; line-height: 1.7; margin-top: 4px; }
</style>
