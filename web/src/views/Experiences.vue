<script setup lang="ts">
// 经验库：系统从人工复核中学到的审核经验。每条经验都经过历史单据回放验证才生效，可以下线、恢复、回滚到任意一版。
import { ElMessage, ElMessageBox } from 'element-plus'
import { computed, onMounted, onUnmounted, ref, watch } from 'vue'
import { api, type EvolutionOverview, type Experience } from '../api'
import { DECISION_LABEL, DECISION_TYPE, dataVersion, tech } from '../utils'

const data = ref<EvolutionOverview | null>(null)
const tab = ref('exp')
const busy = ref(false)
let timer: number | undefined

async function load() {
  data.value = await api.evolution()
  clearTimeout(timer)
  if (data.value.learning.length) timer = window.setTimeout(load, 3000)
}
onMounted(load)
onUnmounted(() => clearTimeout(timer))

const active = computed(() => data.value?.experiences.filter((e) => e.status === 'active') || [])
const others = computed(() => data.value?.experiences.filter((e) => e.status !== 'active') || [])
const STATUS_TYPE: Record<string, string> = { active: 'success', retired: 'info', rejected: 'danger' }

async function act(fn: () => Promise<unknown>, ok: string) {
  busy.value = true
  try { await fn(); ElMessage.success(ok); await load() } catch (e) { ElMessage.error((e as Error).message) } finally { busy.value = false }
}
const setStatus = (e: Experience, status: string) =>
  act(() => api.expStatus(e.code, status), status === 'active' ? `已恢复 ${e.code}` : `已下线 ${e.code}`)
async function rollback(v: number) {
  await ElMessageBox.confirm(`把经验库恢复到第 ${v} 版？之后新增的经验会下线，修改过的经验恢复为当时的内容。`, '回滚经验库', { type: 'warning' })
  await act(() => api.rollback(v), `已回滚到第 ${v} 版`)
}
const stats = computed(() => {
  const a = active.value
  const applied = a.reduce((s, e) => s + (e.applied || 0), 0)
  const helped = a.reduce((s, e) => s + (e.helped || 0), 0)
  return [
    { label: '生效经验', v: `${a.length} 条`, sub: `已下线或未通过 ${others.value.length} 条` },
    { label: '累计触发', v: `${applied} 次`, sub: applied ? `判对 ${helped} 次，准确率 ${Math.round((helped / applied) * 100)}%` : '还没有触发过' },
    { label: '被审核员纠正', v: `${data.value?.corrections ?? 0} 次`, sub: '纠正时系统会分析原因' },
    { label: '当前版本', v: `第 ${data.value?.version ?? '—'} 版`, sub: `回放样本 ${data.value?.cases ?? 0} 张` },
  ]
})
const howOpen = ref(false)
watch(dataVersion, load)
const replayText = (e: Experience) => {
  const r = e.replay as Record<string, number>
  if (!r || r.cases === undefined) return ''
  return `在 ${r.cases} 张已审单据上重跑：修正 ${r.fixed} 张，变错 ${r.broken} 张，共命中 ${r.fired} 张`
}
</script>

<template>
  <div v-if="data" class="page">
    <div class="stats">
      <div v-for="x in stats" :key="x.label" class="card stat">
        <div class="s-l">{{ x.label }}</div><div class="s-v num">{{ x.v }}</div><div class="s-sub">{{ x.sub }}</div>
      </div>
    </div>
    <div class="how">
      <el-button link type="primary" @click="howOpen = !howOpen">{{ howOpen ? '收起' : '经验是怎么来的？' }}</el-button>
      <div v-if="howOpen" class="flow">
        <div class="step"><span class="n">1</span><div><b>审核员纠正</b><span>结论与初审建议不同，并写明理由</span></div></div>
        <div class="step"><span class="n">2</span><div><b>分析原因</b><span>看错票、制度已有规定，还是缺一条规矩</span></div></div>
        <div class="step"><span class="n">3</span><div><b>提炼经验</b><span>写成可以自动核对的检查</span></div></div>
        <div class="step"><span class="n">4</span><div><b>回放验证</b><span>在已审单据上重跑，修正这张、不弄错别的</span></div></div>
        <div class="step"><span class="n">5</span><div><b>生效并跟踪</b><span>判错多了自动下线</span></div></div>
      </div>
    </div>
    <el-alert v-if="data.learning.length" type="warning" :closable="false" show-icon title="正在从一次复核中学习…" class="intro" />

    <el-tabs v-model="tab">
      <el-tab-pane :label="`生效中的经验（${active.length}）`" name="exp">
        <el-empty v-if="!active.length" description="经验库是空的。在单据详情里给出与初审建议不同的结论并写明理由，系统就会开始学习。" />
        <div v-for="e in active" :key="e.code" class="card exp">
          <div class="row">
            <b class="t">{{ e.title }}</b>
            <el-tag size="small" :type="DECISION_TYPE[e.action]">{{ e.action_zh }}</el-tag>
            <el-tag v-for="s in e.subtypes_zh" :key="s" size="small" effect="plain" type="info">{{ s }}</el-tag>
            <span class="spacer" />
            <span class="muted small mono">{{ e.code }} · 第 {{ e.version }} 版</span>
            <el-button size="small" text type="danger" :disabled="busy" @click="setStatus(e, 'retired')">下线</el-button>
          </div>
          <div class="body">
            <div>
              <div class="cond">{{ e.condition }}</div>
              <div class="muted small">回放验证：{{ replayText(e) }}</div>
              <div class="muted small">来自复核：
            <span v-for="(c, i) in e.source_cases" :key="c.claim_no">{{ i ? '、' : '' }}{{ c.claim_no }}（{{ c.title }}）</span>
            · {{ e.updated_at }}
              </div>
            </div>
            <div class="nums">
              <div><b>{{ e.applied }}</b><span>触发</span></div>
              <div><b class="good">{{ e.helped }}</b><span>判对</span></div>
              <div><b :class="{ bad: e.hurt }">{{ e.hurt }}</b><span>判错</span></div>
            </div>
          </div>
          <div v-if="tech" class="tech">
            <div class="muted small">可执行检查（为 True 表示有问题）</div>
            <pre class="mono">{{ e.check }}</pre>
            <div v-for="(h, i) in e.history" :key="i" class="muted small">第 {{ h.version }} 版：{{ h.why }}<span v-if="h.check" class="mono">｜{{ h.check }}</span></div>
          </div>
        </div>
      </el-tab-pane>

      <el-tab-pane :label="`学习记录（${data.events.length}）`" name="events">
        <el-table :data="data.events" size="small">
          <el-table-column label="报销单" width="150">
            <template #default="{ row }">
              <router-link v-if="!row.history" :to="`/claims/${row.claim_no}`">{{ row.claim_no }}</router-link>
              <span v-else>{{ row.claim_no }}</span>
              <div class="muted small">{{ row.history ? '历史单据' : row.at }}</div>
            </template>
          </el-table-column>
          <el-table-column label="初审 → 审核员" width="170">
            <template #default="{ row }">
              <el-tag size="small" :type="DECISION_TYPE[row.system]">{{ DECISION_LABEL[row.system] || row.system }}</el-tag>
              →
              <el-tag size="small" :type="DECISION_TYPE[row.final]">{{ DECISION_LABEL[row.final] }}</el-tag>
            </template>
          </el-table-column>
          <el-table-column label="审核员的理由" prop="comment" min-width="200" />
          <el-table-column label="原因" prop="attribution_zh" width="130" />
          <el-table-column label="结果" min-width="260">
            <template #default="{ row }">{{ row.outcome }}</template>
          </el-table-column>
        </el-table>
      </el-tab-pane>

      <el-tab-pane :label="`版本记录（${data.versions.length}）`" name="versions">
        <el-timeline>
          <el-timeline-item v-for="v in data.versions" :key="v.version" :timestamp="`第 ${v.version} 版 · ${v.at}`" placement="top">
            <div class="row">
              <span>{{ v.note }}</span>
              <span class="muted small">（生效 {{ v.active }} 条：{{ v.codes.join('、') || '无' }}）</span>
              <span class="spacer" />
              <el-button v-if="v.version !== data.version" size="small" text type="primary" :disabled="busy" @click="rollback(v.version)">回滚到这一版</el-button>
              <el-tag v-else size="small">当前</el-tag>
            </div>
          </el-timeline-item>
        </el-timeline>
      </el-tab-pane>

      <el-tab-pane :label="`下线和未通过的（${others.length}）`" name="others">
        <el-empty v-if="!others.length" description="没有" />
        <div v-for="e in others" :key="e.code" class="card exp dim">
          <div class="row">
            <b class="t">{{ e.title }}</b>
            <el-tag size="small" :type="STATUS_TYPE[e.status]">{{ e.status_zh }}</el-tag>
            <span class="spacer" />
            <span class="muted small mono">{{ e.code }}</span>
            <el-button v-if="e.status === 'retired'" size="small" text type="primary" :disabled="busy" @click="setStatus(e, 'active')">恢复</el-button>
          </div>
          <div class="cond">{{ e.condition }}</div>
          <div class="muted small">
            来自复核：{{ e.source_cases.map((c) => c.claim_no).join('、') }}
            <template v-if="e.status === 'retired'"> · 触发 {{ e.applied }} 次，判错 {{ e.hurt }} 次</template>
          </div>
          <div v-if="e.status === 'rejected' && e.history.length" class="muted small">{{ e.history[e.history.length - 1].why }}</div>
          <pre v-if="tech && e.check" class="mono">{{ e.check }}</pre>
        </div>
      </el-tab-pane>
    </el-tabs>
  </div>
</template>

<style scoped>
.stats { display: grid; grid-template-columns: repeat(4, 1fr); gap: 14px; }
.stats .card + .card { margin-top: 0; }
.stat { padding: 14px 18px; }
.s-l { color: var(--fa-text-2); font-size: 13px; }
.s-v { font-size: 22px; font-weight: 600; margin: 4px 0 2px; color: #1f2d3d; }
.s-sub { font-size: 12px; color: var(--fa-text-3); }
.how { margin: 8px 0 4px; }
.how .flow { margin-top: 8px; }
.intro { margin-bottom: 12px; }
.exp { padding: 14px 16px; margin-bottom: 10px; }
.exp .row { gap: 8px; align-items: center; }
.exp .t { font-size: 15px; }
.flow { display: grid; grid-template-columns: repeat(5, 1fr); gap: 10px; margin-bottom: 16px; }
.step { display: flex; gap: 10px; align-items: flex-start; background: #fff; border: 1px solid var(--fa-border); border-radius: 8px; padding: 10px 12px; }
.step .n { flex: none; width: 22px; height: 22px; border-radius: 50%; background: #409eff; color: #fff; font-size: 12px; display: grid; place-items: center; }
.step b { display: block; font-size: 14px; margin-bottom: 2px; }
.step span:not(.n) { font-size: 12px; color: var(--fa-text-3); line-height: 1.5; }
.body { display: grid; grid-template-columns: minmax(0, 1fr) auto; gap: 24px; align-items: center; margin-top: 8px; }
.body .small { margin-top: 4px; }
.cond { color: #303133; font-size: 14px; line-height: 1.6; }
.nums { display: flex; gap: 22px; text-align: center; }
.nums b { display: block; font-size: 20px; font-weight: 600; }
.nums span { font-size: 12px; color: var(--fa-text-3); }
.good { color: #67c23a; }
.bad { color: #f56c6c; }
.dim { opacity: 0.85; }
.tech { margin-top: 8px; padding-top: 8px; border-top: 1px dashed #e4e7ed; }
pre { background: #f7f8fa; padding: 6px 8px; border-radius: 4px; white-space: pre-wrap; word-break: break-all; margin: 4px 0; font-size: 12px; }
.small { font-size: 12px; }
</style>
