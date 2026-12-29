<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from './api'

const route = useRoute()
const health = ref<{ llm: boolean; agents_ready: boolean } | null>(null)

onMounted(async () => {
  try { health.value = await api.health() } catch { health.value = null }
})

const nav = [
  { to: '/', label: '概览', match: (p: string) => p === '/' },
  { to: '/claims', label: '单据', match: (p: string, q: Record<string, unknown>) => p.startsWith('/claims') && q.status !== 'pending_human' },
  { to: '/claims?status=pending_human', label: '人工复核', match: (_p: string, q: Record<string, unknown>) => q.status === 'pending_human' },
]
</script>

<template>
  <header class="header">
    <div class="brand">
      <span class="logo">FA</span>
      <span>FinAudit 审单工作台</span>
      <span class="sub">澜川数智集团 · 财务共享中心（虚构企业）</span>
    </div>
    <nav>
      <router-link v-for="n in nav" :key="n.to" :to="n.to" :class="{ active: n.match(route.path, route.query) }">{{ n.label }}</router-link>
    </nav>
    <div class="spacer" />
    <el-tooltip v-if="health" :content="health.llm ? '已配置大模型，可使用 Agent 审核' : '未配置大模型，只能“仅规则”审核'">
      <span class="dot" :class="health.llm ? 'on' : 'off'">{{ health.llm ? '大模型已连接' : '大模型未配置' }}</span>
    </el-tooltip>
  </header>
  <router-view :key="route.fullPath" />
</template>

<style scoped>
.header {
  height: 56px; background: var(--fa-header); color: #fff; display: flex; align-items: center; gap: 28px; padding: 0 24px;
  position: sticky; top: 0; z-index: 10;
}
.brand { display: flex; align-items: center; gap: 10px; font-size: 16px; font-weight: 600; }
.logo { background: #409eff; border-radius: 6px; width: 28px; height: 28px; display: grid; place-items: center; font-size: 13px; }
.sub { font-size: 12px; font-weight: 400; color: #a9b4c2; }
nav { display: flex; gap: 4px; }
nav a { color: #cfd8e3; text-decoration: none; padding: 6px 14px; border-radius: 6px; }
nav a:hover { color: #fff; background: rgba(255, 255, 255, 0.08); }
nav a.active { color: #fff; background: rgba(64, 158, 255, 0.35); }
.spacer { flex: 1; }
.dot { font-size: 12px; color: #cfd8e3; display: flex; align-items: center; gap: 6px; }
.dot::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: #909399; }
.dot.on::before { background: #67c23a; }
.dot.off::before { background: #e6a23c; }
</style>
