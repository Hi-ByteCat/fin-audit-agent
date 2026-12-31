<script setup lang="ts">
// 初审过程：每一步一句白话；打开“技术细节”时显示工具名、参数和返回原文。审核进行中时实时追加。
import { computed } from 'vue'
import type { TraceEvent } from '../api'
import { tech } from '../utils'

const props = defineProps<{ events: TraceEvent[]; running?: boolean; runningText?: string }>()

interface Row { kind: string; title: string; text: string; raw: TraceEvent[] }

// 连续的“查看附件”合并成一行；没有内容的阶段标记在非技术模式下省略
const rows = computed<Row[]>(() => {
  const out: Row[] = []
  for (const e of props.events) {
    const z = e.zh || { kind: 'info', title: String(e.type), text: '' }
    if (e.type === 'text' && !e.content) continue
    if (!tech.value && z.kind === 'stage') continue
    const prev = out[out.length - 1]
    if (z.kind === 'decision' && prev?.kind === 'decision' && prev.title === z.title) continue // 结论只写一次
    if (e.type === 'tool' && e.name === 'get_attachment' && prev && prev.raw[0].name === 'get_attachment') {
      const att = String((e.args as Record<string, unknown>)?.att_no || '')
      if (!prev.title.includes(att)) prev.title = prev.title.replace('的识别结果', `、${att} 的识别结果`)
      prev.raw.push(e)
      continue
    }
    out.push({ kind: z.kind, title: z.title, text: z.text, raw: [e] })
  }
  return out
})

const COLOR: Record<string, string> = {
  stage: '#c0c4cc', info: '#909399', tool: '#409eff', fix: '#67c23a', warn: '#e6a23c', blocked: '#f56c6c',
  decision: '#303133', say: '#c0c4cc', done: '#67c23a', error: '#f56c6c',
}
const fmt = (x: unknown) => JSON.stringify(x, null, 1)
</script>

<template>
  <el-timeline class="tl">
    <el-timeline-item v-for="(r, i) in rows" :key="i" :color="COLOR[r.kind]" :hollow="r.kind === 'stage' || r.kind === 'info'">
      <div class="title" :class="`k-${r.kind}`">{{ r.title }}</div>
      <div v-if="r.text" class="text" :class="`k-${r.kind}`">{{ r.text }}</div>
      <pre v-if="tech && r.raw[0].type === 'evolve' && (r.raw[0] as any).check" class="mono">{{ (r.raw[0] as any).check }}</pre>
      <el-collapse v-if="tech && r.raw.some((x) => x.type === 'tool')" class="io">
        <el-collapse-item :title="`技术详情：${r.raw.map((x) => x.name).join('、')}`">
          <template v-for="(x, k) in r.raw" :key="k">
            <div class="muted mono">{{ x.name }} 参数</div>
            <pre class="mono">{{ fmt(x.args) }}</pre>
            <div class="muted mono">返回</div>
            <pre class="mono">{{ fmt(x.result) }}</pre>
          </template>
        </el-collapse-item>
      </el-collapse>
    </el-timeline-item>
    <el-timeline-item v-if="running" color="#409eff">
      <span class="muted">{{ runningText || '正在初审…' }}</span>
    </el-timeline-item>
  </el-timeline>
</template>

<style scoped>
.tl { padding-left: 2px; }
.title { font-weight: 500; }
.title.k-info, .title.k-stage { font-weight: 400; color: var(--fa-text-2); }
.title.k-blocked { color: #f56c6c; }
.title.k-fix { color: #529b2e; }
.text { margin-top: 5px; line-height: 1.7; color: var(--fa-text-2); }
.text.k-decision, .text.k-blocked, .text.k-fix { background: #f5f7fa; border-radius: 6px; padding: 8px 10px; color: #303133; }
.text.k-say { font-style: italic; }
.io { margin-top: 4px; border: none; }
.io :deep(.el-collapse-item__header) { height: 28px; font-size: 12px; color: var(--fa-text-3); border: none; background: transparent; }
.io :deep(.el-collapse-item__wrap) { border: none; background: transparent; }
.io :deep(.el-collapse-item__content) { padding-bottom: 4px; }
pre { margin: 2px 0 6px; white-space: pre-wrap; word-break: break-all; background: #f5f7fa; padding: 6px 8px; border-radius: 4px; max-height: 240px; overflow: auto; }
</style>
