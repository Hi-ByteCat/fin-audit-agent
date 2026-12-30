<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRouter } from 'vue-router'
import { ElMessage, ElMessageBox } from 'element-plus'
import { api } from '../api'
import { DECISION_TYPE, STATUS_TYPE, money } from '../utils'

const router = useRouter()
const d = ref<Record<string, any> | null>(null)
const loading = ref(true)

async function load() {
  loading.value = true
  try { d.value = await api.home() } catch (e) { ElMessage.error((e as Error).message) } finally { loading.value = false }
}
onMounted(load)

async function resetAll() {
  await ElMessageBox.confirm('清除演示中的全部审核结果、人工复核记录和新建的报销单，恢复到初始数据。确定吗？', '重置演示环境', { type: 'warning' })
  await api.resetAll()
  ElMessage.success('已重置')
  load()
}
</script>

<template>
  <div class="page" v-loading="loading">
    <template v-if="d">
      <div class="row" style="margin-bottom: 16px">
        <h1 class="page-title" style="margin: 0">工作台</h1>
        <span class="spacer" />
        <el-button size="small" text @click="resetAll">重置演示环境</el-button>
      </div>

      <div class="todo">
        <div class="card stat clickable" @click="router.push('/claims?status=submitted')">
          <div class="label">待审核的报销单</div>
          <div class="big num">{{ d.pending }}</div>
          <div class="muted small">交给 AI 审核，或用规则快审</div>
        </div>
        <div class="card stat clickable warn" @click="router.push('/claims?status=pending_human')">
          <div class="label">需要你复核</div>
          <div class="big num">{{ d.pending_human }}</div>
          <div class="muted small">AI 拿不准的单据，不会自己猜</div>
        </div>
        <div class="card stat">
          <div class="label">今天 AI 已审</div>
          <div class="big num">{{ d.today_reviews }}</div>
          <div class="muted small">
            <template v-if="d.today_reviews">平均每张 {{ d.avg_seconds }} 秒 ·
              <span v-for="(n, k) in d.today_decisions" :key="k">{{ k }} {{ n }}　</span></template>
            <template v-else>还没有审核记录</template>
          </div>
        </div>
      </div>

      <div class="actions">
        <div class="card action clickable" @click="router.push('/quick')">
          <div class="icon">🧾</div>
          <div>
            <div class="a-title">票据快检</div>
            <div class="muted">拖进发票照片或截图，马上看抬头、查验、是否报销过、是否超期</div>
          </div>
        </div>
        <div class="card action clickable" @click="router.push('/new')">
          <div class="icon">📤</div>
          <div>
            <div class="a-title">新建报销单</div>
            <div class="muted">上传票据，自动识别并生成费用明细，提交后由 AI 审核</div>
          </div>
        </div>
      </div>

      <div class="grid2">
        <div class="card">
          <div class="card-title">需要你复核的单据
            <span class="spacer" /><el-button v-if="d.pending_human" text type="primary" size="small" @click="router.push('/claims?status=pending_human')">全部</el-button>
          </div>
          <el-empty v-if="!d.pending_human_list.length" :image-size="56" description="没有需要复核的单据" />
          <div v-for="c in d.pending_human_list" :key="c.claim_no" class="li clickable" @click="router.push(`/claims/${c.claim_no}`)">
            <div class="row">
              <b>{{ c.title }}</b><span class="muted small">{{ c.employee }} · {{ c.subtype_label }}</span>
              <span class="spacer" /><span class="num">{{ money(c.total) }}</span>
            </div>
            <div v-if="c.reason" class="reason">{{ c.reason }}</div>
          </div>
        </div>
        <div class="card">
          <div class="card-title">最近的审核</div>
          <el-empty v-if="!d.recent.length" :image-size="56" description="还没有审核记录，去“报销单”里挑一张试试" />
          <div v-for="c in d.recent" :key="c.claim_no + c.at" class="li clickable" @click="router.push(`/claims/${c.claim_no}`)">
            <div class="row">
              <el-tag :type="DECISION_TYPE[c.decision]" size="small">{{ c.decision_label }}</el-tag>
              <b>{{ c.title }}</b><span class="muted small">{{ c.employee }}</span>
              <span class="spacer" />
              <el-tag :type="STATUS_TYPE[c.status]" size="small" effect="plain">{{ c.status_label }}</el-tag>
            </div>
            <div class="reason">{{ c.reason }}</div>
            <div class="muted small">{{ c.mode }} · {{ c.seconds.toFixed(1) }} 秒 · {{ c.at.slice(5) }}</div>
          </div>
        </div>
      </div>
    </template>
  </div>
</template>

<style scoped>
.small { font-size: 12px; }
.todo { display: grid; grid-template-columns: repeat(3, 1fr); gap: 16px; margin-bottom: 16px; }
.todo .card + .card, .actions .card + .card, .grid2 .card + .card { margin-top: 0; }
.stat .label { color: var(--fa-text-2); }
.stat .big { font-size: 34px; font-weight: 600; margin: 4px 0; }
.stat.warn .big { color: #e6a23c; }
.actions { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; margin-bottom: 16px; }
.action { display: flex; gap: 16px; align-items: center; padding: 20px 22px; border: 1px solid #b3d8ff; background: linear-gradient(135deg, #f4f9ff, #fff); }
.action:hover { border-color: #409eff; box-shadow: 0 2px 12px rgba(64, 158, 255, 0.15); }
.icon { font-size: 30px; }
.a-title { font-size: 17px; font-weight: 600; margin-bottom: 4px; color: #1f2d3d; }
.grid2 { display: grid; grid-template-columns: 1fr 1fr; gap: 16px; }
.li { padding: 10px 4px; border-top: 1px solid #f0f2f5; }
.li:hover { background: #fafbfc; }
.li .row { gap: 8px; }
.reason { margin: 6px 0 2px; font-size: 13px; color: var(--fa-text-2); line-height: 1.6; }
.li { padding: 12px 6px; }
</style>
