<script setup lang="ts">
import { onMounted, ref } from 'vue'
import { useRoute } from 'vue-router'
import { api } from './api'
import { tech } from './utils'

const route = useRoute()
const health = ref<{ llm: boolean; vlm: boolean } | null>(null)

onMounted(async () => {
  try { health.value = await api.health() } catch { health.value = null }
})

const nav = [
  { to: '/', label: '工作台', match: (p: string) => p === '/' },
  { to: '/claims', label: '报销单', match: (p: string, q: Record<string, unknown>) => p.startsWith('/claims') && q.status !== 'pending_human' },
  { to: '/claims?status=pending_human', label: '人工复核', match: (_p: string, q: Record<string, unknown>) => q.status === 'pending_human' },
  { to: '/quick', label: '票据快检', match: (p: string) => p === '/quick' },
  { to: '/experiences', label: '经验库', match: (p: string) => p === '/experiences' },
  { to: '/metrics', label: '系统效果', match: (p: string) => p === '/metrics' },
]
</script>

<template>
  <header class="header">
    <router-link to="/" class="brand">
      <span class="logo">审</span>
      <span>智能审单工作台</span>
      <span class="sub">澜川数智集团 · 财务共享中心（虚构企业，演示数据）</span>
    </router-link>
    <nav>
      <router-link v-for="n in nav" :key="n.to" :to="n.to" :class="{ active: n.match(route.path, route.query) }">{{ n.label }}</router-link>
    </nav>
    <div class="spacer" />
    <router-link to="/new"><el-button type="primary" size="small">+ 新建报销单</el-button></router-link>
    <el-tooltip content="显示核验项编号、AI 调用的工具和参数、识别可靠度等技术细节">
      <label class="techsw"><el-switch v-model="tech" size="small" style="--el-switch-off-color: #4c5a6b" /><span>技术细节</span></label>
    </el-tooltip>
    <el-tooltip v-if="health" :content="health.llm ? 'AI 审核可用' : '未配置大模型，只能使用规则快审'">
      <span class="dot" :class="health.llm ? 'on' : 'off'">{{ health.llm ? 'AI 在线' : 'AI 未配置' }}</span>
    </el-tooltip>
  </header>
  <router-view :key="route.fullPath" />
</template>

<style scoped>
.header {
  height: 56px; background: var(--fa-header); color: #fff; display: flex; align-items: center; gap: 22px; padding: 0 24px;
  position: sticky; top: 0; z-index: 10;
}
.brand { display: flex; align-items: center; gap: 10px; font-size: 16px; font-weight: 600; color: #fff; text-decoration: none; }
.logo { background: #409eff; border-radius: 6px; width: 28px; height: 28px; display: grid; place-items: center; font-size: 14px; }
.sub { font-size: 12px; font-weight: 400; color: #a9b4c2; }
nav { display: flex; gap: 4px; }
nav a { color: #cfd8e3; text-decoration: none; padding: 6px 14px; border-radius: 6px; }
nav a:hover { color: #fff; background: rgba(255, 255, 255, 0.08); }
nav a.active { color: #fff; background: rgba(64, 158, 255, 0.35); }
.spacer { flex: 1; }
.techsw { display: flex; align-items: center; gap: 6px; font-size: 12px; color: #cfd8e3; cursor: pointer; }
.dot { font-size: 12px; color: #cfd8e3; display: flex; align-items: center; gap: 6px; }
.dot::before { content: ''; width: 8px; height: 8px; border-radius: 50%; background: #909399; }
.dot.on::before { background: #67c23a; }
.dot.off::before { background: #e6a23c; }
@media (max-width: 1350px) { .sub { display: none; } }
</style>
