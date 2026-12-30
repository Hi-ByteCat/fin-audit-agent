<script setup lang="ts">
// 学习曲线：横轴是已处理（经人工复核）的单据数，纵轴是在留出测试集上的指标。
// 线条 2px、检查点圆点 8px；悬停时竖线对齐到最近的检查点，提示框列出各条线的值；可切换为表格。
// 各条线终点常常重合，所以不在线尾直接标注，用图例 + 悬停提示 + 表格识别。
import { computed, onBeforeUnmount, onMounted, ref } from 'vue'

export interface CurveSeries { key: string; label: string; color: string; dashed?: boolean; points: { x: number; y: number }[] }

const props = defineProps<{ series: CurveSeries[]; yLabel: string; xMax: number; lowerIsBetter?: boolean }>()

// 按容器的实际宽度画（不缩放 viewBox），字号和线宽保持真实像素
const box = ref<HTMLElement | null>(null)
const W = ref(800)
const H = 280, M = { l: 44, r: 16, t: 12, b: 38 }
const ph = H - M.t - M.b
const pw = computed(() => W.value - M.l - M.r)
let ro: ResizeObserver | undefined
onMounted(() => {
  ro = new ResizeObserver(() => { if (box.value) W.value = Math.max(320, box.value.clientWidth) })
  if (box.value) { W.value = Math.max(320, box.value.clientWidth); ro.observe(box.value) }
})
onBeforeUnmount(() => ro?.disconnect())
const sx = (x: number) => M.l + (x / props.xMax) * pw.value
const sy = (y: number) => M.t + (1 - y) * ph
const yTicks = [0, 0.25, 0.5, 0.75, 1]
const xs = computed(() => [...new Set(props.series.flatMap((s) => s.points.map((p) => p.x)))].sort((a, b) => a - b))
const path = (s: CurveSeries) => s.points.map((p, i) => `${i ? 'L' : 'M'}${sx(p.x).toFixed(1)},${sy(p.y).toFixed(1)}`).join('')
const pct = (v: number | undefined) => (v === undefined ? '—' : `${(v * 100).toFixed(1)}%`)

const hover = ref<number | null>(null)
function onMove(ev: MouseEvent) {
  const svg = ev.currentTarget as SVGSVGElement
  const r = svg.getBoundingClientRect()
  const x = ev.clientX - r.left
  if (x < M.l - 10 || x > W.value - M.r + 10) { hover.value = null; return }
  let best = xs.value[0], d = Infinity
  for (const v of xs.value) { const dd = Math.abs(sx(v) - x); if (dd < d) { d = dd; best = v } }
  hover.value = best
}
const at = (s: CurveSeries, x: number) => s.points.find((p) => p.x === x)?.y
const tipLeft = computed(() => (hover.value === null ? 0 : (sx(hover.value) / W.value) * 100))
// 第一条（主方案）最后画，重合时在最上层
const drawOrder = computed(() => [...props.series].reverse())
const showTable = ref(false)
</script>

<template>
  <div class="lc">
    <div class="legend">
      <span v-for="s in series" :key="s.key" class="lg">
        <svg width="22" height="10"><line x1="1" y1="5" x2="21" y2="5" :stroke="s.color" stroke-width="2"
          :stroke-dasharray="s.dashed ? '5 3' : undefined" stroke-linecap="round" /></svg>
        {{ s.label }}
      </span>
      <span class="spacer" />
      <el-button size="small" text @click="showTable = !showTable">{{ showTable ? '看图' : '看表格' }}</el-button>
    </div>
    <div v-show="!showTable" ref="box" class="plot">
      <svg :width="W" :height="H" class="svg" @mousemove="onMove" @mouseleave="hover = null">
        <g>
          <line v-for="t in yTicks" :key="t" :x1="M.l" :x2="W - M.r" :y1="sy(t)" :y2="sy(t)" class="grid" />
          <text v-for="t in yTicks" :key="`t${t}`" :x="M.l - 6" :y="sy(t) + 4" class="tick" text-anchor="end">{{ t * 100 }}%</text>
          <text v-for="x in xs" :key="`x${x}`" :x="sx(x)" :y="H - M.b + 16" class="tick" text-anchor="middle">{{ x }}</text>
          <text :x="M.l + pw / 2" :y="H - 2" class="axis" text-anchor="middle">已复核的单据数（张）</text>
        </g>
        <line v-if="hover !== null" :x1="sx(hover)" :x2="sx(hover)" :y1="M.t" :y2="M.t + ph" class="cross" />
        <g v-for="s in drawOrder" :key="s.key">
          <path :d="path(s)" fill="none" :stroke="s.color" stroke-width="2" stroke-linejoin="round" stroke-linecap="round"
                :stroke-dasharray="s.dashed ? '6 4' : undefined" />
          <circle v-for="p in s.points" :key="p.x" :cx="sx(p.x)" :cy="sy(p.y)" :r="hover === p.x ? 5 : 4"
                  :fill="s.color" class="dot" />
        </g>
        <rect :x="M.l - 10" :y="M.t" :width="pw + 20" :height="ph" fill="transparent" />
      </svg>
      <div v-if="hover !== null" class="tip" :style="{ left: `${tipLeft}%`, transform: tipLeft > 60 ? 'translateX(-105%)' : 'translateX(8px)' }">
        <div class="tip-h">已复核 {{ hover }} 张</div>
        <div v-for="s in series" :key="s.key" class="tip-r">
          <svg width="10" height="10"><circle cx="5" cy="5" r="4" :fill="s.color" /></svg>
          <span>{{ s.label }}</span><b>{{ pct(at(s, hover)) }}</b>
        </div>
      </div>
    </div>
    <el-table v-if="showTable" :data="xs.map((x) => ({ x, ...Object.fromEntries(series.map((s) => [s.key, pct(at(s, x))])) }))" size="small" border>
      <el-table-column prop="x" label="已复核单据数" width="110" />
      <el-table-column v-for="s in series" :key="s.key" :prop="s.key" :label="s.label" />
    </el-table>
    <div class="muted small cap">纵轴：{{ yLabel }}{{ lowerIsBetter ? '（越低越好）' : '（越高越好）' }}</div>
  </div>
</template>

<style scoped>
.lc { position: relative; }
.legend { display: flex; flex-wrap: wrap; gap: 6px 16px; align-items: center; font-size: 13px; color: #303133; margin-bottom: 6px; }
.lg { display: inline-flex; align-items: center; gap: 6px; }
.plot { position: relative; }
.svg { display: block; }
.grid { stroke: #ebeef5; stroke-width: 1; }
.tick { font-size: 11px; fill: #909399; }
.axis { font-size: 12px; fill: #606266; }
.cross { stroke: #c0c4cc; stroke-width: 1; }
.dot { stroke: #fff; stroke-width: 2; }
.tip { position: absolute; top: 8px; background: #fff; border: 1px solid #e4e7ed; border-radius: 6px; padding: 8px 10px;
  box-shadow: 0 2px 10px rgba(0, 0, 0, 0.08); font-size: 12px; pointer-events: none; min-width: 220px; }
.tip-h { color: #606266; margin-bottom: 4px; }
.tip-r { display: flex; align-items: center; gap: 6px; color: #303133; line-height: 20px; }
.tip-r b { margin-left: auto; font-weight: 600; }
.cap { margin-top: 4px; }
.spacer { flex: 1; }
</style>
