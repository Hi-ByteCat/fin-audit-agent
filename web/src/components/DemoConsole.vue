<script setup lang="ts">
// 演示控制台：批量初审、经验库场景、重置数据。业务页面上不放这些演示用的控件。
import { ref, watch } from 'vue'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { dataVersion, demoOpen } from '../utils'

const info = ref<{ unreviewed: number; running: number; llm: boolean } | null>(null)
const exp = ref<{ version: number; active: number } | null>(null)
const n = ref(10)
const busy = ref(false)

async function load() {
  const h = await api.home()
  info.value = { unreviewed: h.unreviewed, running: h.running, llm: h.llm }
  const e = await api.evolution()
  exp.value = { version: e.version, active: e.experiences.filter((x) => x.status === 'active').length }
}
watch(demoOpen, (v) => v && load())

async function act(fn: () => Promise<unknown>, msg: string) {
  busy.value = true
  try {
    await fn()
    ElMessage.success(msg)
    dataVersion.value++
    await load()
  } catch (e) {
    ElMessage.error((e as Error).message)
  } finally {
    busy.value = false
  }
}
const queue = (mode: string) => act(() => api.reviewQueue(mode, n.value), `已开始初审 ${n.value} 张，完成后出现在“我的待办”`)
async function preset(kind: string) {
  await ElMessageBox.confirm(kind === 'empty'
    ? '清空经验库，从零开始。之后在单据详情里给出与初审建议不同的结论并写明理由，就能看到系统现场学习。'
    : '载入系统在离线评测中，从 448 张历史单据的复核里学到的经验。', '经验库', { type: 'warning' })
  await act(() => api.preset(kind), '已完成')
}
async function reset() {
  await ElMessageBox.confirm('清除全部初审结果、复核记录和新建的单据，恢复到初始数据。', '重置演示数据', { type: 'warning' })
  await act(() => api.resetAll(), '已重置')
}
function resetGuide() {
  for (const k of Object.keys(localStorage)) if (k.startsWith('fa-tour-')) localStorage.removeItem(k)
  ElMessage.success('下次打开待办页和单据详情时会重新显示使用引导')
}
</script>

<template>
  <el-drawer v-model="demoOpen" title="演示控制台" size="400px">
    <div class="note">
      企业、员工、票据均为虚构的演示数据，票据图片带“仿真样例”水印。发票查验平台是模拟的，只认识本系统生成的发票。
    </div>

    <div class="sec">
      <div class="h">模拟新单据到达</div>
      <div class="muted small">正式环境中单据提交后自动初审。这里有 <b>{{ info?.unreviewed ?? '—' }}</b> 张还没有初审<template v-if="info?.running">，{{ info.running }} 张正在初审</template>。</div>
      <div class="row">
        <el-select v-model="n" style="width: 90px"><el-option v-for="x in [5, 10, 20]" :key="x" :value="x" :label="`${x} 张`" /></el-select>
        <el-button type="primary" :loading="busy" :disabled="!info?.llm" @click="queue('agent')">智能初审</el-button>
        <el-button :loading="busy" @click="queue('rules')">规则初审</el-button>
      </div>
      <div class="muted small">智能初审每张约 10–15 秒；规则初审只按制度核对，不调用大模型。</div>
    </div>

    <div class="sec">
      <div class="h">经验库场景</div>
      <div class="muted small">当前第 {{ exp?.version ?? '—' }} 版，生效 {{ exp?.active ?? '—' }} 条。</div>
      <div class="row">
        <el-button :loading="busy" @click="preset('learned')">载入学到的经验</el-button>
        <el-button :loading="busy" @click="preset('empty')">清空，从头学</el-button>
      </div>
    </div>

    <div class="sec">
      <div class="h">数据</div>
      <div class="row">
        <el-button type="danger" plain :loading="busy" @click="reset">重置演示数据</el-button>
        <el-button @click="resetGuide">重新显示使用引导</el-button>
      </div>
    </div>
  </el-drawer>
</template>

<style scoped>
.note { background: #f7f8fa; border-radius: 6px; padding: 10px 12px; font-size: 13px; line-height: 1.7; color: var(--fa-text-2); }
.sec { margin-top: 22px; }
.h { font-weight: 600; margin-bottom: 6px; }
.row { margin: 10px 0 6px; gap: 8px; }
.small { font-size: 12px; line-height: 1.6; }
</style>
