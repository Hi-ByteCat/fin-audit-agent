<script setup lang="ts">
// 整体框架：左侧导航，顶栏放页面标题、单号搜索和常用操作；演示用的控件收在“演示控制台”里。
import { computed, onMounted, ref } from 'vue'
import { useRoute, useRouter } from 'vue-router'
import { Collection, DataAnalysis, Document, Finished, Search, Tickets } from '@element-plus/icons-vue'
import { api } from './api'
import DemoConsole from './components/DemoConsole.vue'
import { demoOpen, reviewer, tech, tourNonce } from './utils'

const route = useRoute()
const router = useRouter()
const health = ref<{ llm: boolean; vlm: boolean } | null>(null)
const q = ref('')
onMounted(async () => {
  try { health.value = await api.health() } catch { health.value = null }
})

const nav = [
  { to: '/', label: '我的待办', icon: Finished, match: (p: string) => p === '/' },
  { to: '/claims', label: '单据中心', icon: Document, match: (p: string) => p.startsWith('/claims') || p === '/new' },
  { to: '/quick', label: '票据快检', icon: Tickets, match: (p: string) => p === '/quick' },
  { to: '/experiences', label: '经验库', icon: Collection, match: (p: string) => p === '/experiences' },
  { to: '/metrics', label: '运营看板', icon: DataAnalysis, match: (p: string) => p === '/metrics' },
]
const title = computed(() => (route.meta.title as string) || '')
function search() {
  const v = q.value.trim()
  if (!v) return
  q.value = ''
  if (/^(BX|FK|BXU)[A-Z0-9]{6,}$/i.test(v)) router.push(`/claims/${v.toUpperCase()}`)
  else router.push({ path: '/claims', query: { q: v } })
}
// 待办页和单据详情有分步引导；其他页面回到待办页看
function guide() {
  if (route.path === '/' || /^\/claims\/[^/]+$/.test(route.path)) tourNonce.value++
  else router.push('/?tour=1')
}
</script>

<template>
  <div class="shell">
    <aside class="side">
      <router-link to="/" class="brand">
        <span class="logo">审</span>
        <div><div class="b1">智能审单</div><div class="b2">财务共享中心</div></div>
      </router-link>
      <nav>
        <router-link v-for="n in nav" :key="n.to" :to="n.to" :class="{ active: n.match(route.path) }">
          <el-icon><component :is="n.icon" /></el-icon><span>{{ n.label }}</span>
        </router-link>
      </nav>
      <div class="spacer" />
      <div class="org">澜川数智集团</div>
    </aside>
    <div class="main">
      <header class="top">
        <span class="crumb">{{ title }}</span>
        <el-input v-model="q" class="search" placeholder="单号、事由或报销人" :prefix-icon="Search" clearable @keyup.enter="search" />
        <span class="spacer" />
        <el-tooltip v-if="health && !health.llm" content="未配置大模型，只能使用规则初审">
          <el-tag type="warning" size="small">大模型未配置</el-tag>
        </el-tooltip>
        <router-link to="/new"><el-button type="primary">新建报销单</el-button></router-link>
        <el-dropdown trigger="click">
          <span class="user"><span class="avatar">{{ reviewer.slice(0, 1) }}</span>{{ reviewer }}</span>
          <template #dropdown>
            <el-dropdown-menu>
              <el-dropdown-item @click="guide">使用引导</el-dropdown-item>
              <el-dropdown-item @click="tech = !tech">{{ tech ? '隐藏' : '显示' }}技术细节</el-dropdown-item>
              <el-dropdown-item divided @click="demoOpen = true">演示控制台</el-dropdown-item>
            </el-dropdown-menu>
          </template>
        </el-dropdown>
      </header>
      <router-view :key="route.fullPath" />
    </div>
    <DemoConsole />
  </div>
</template>

<style scoped>
.shell { display: flex; min-height: 100vh; }
.side { width: 200px; flex: none; background: var(--fa-header); color: #cfd8e3; display: flex; flex-direction: column;
  position: sticky; top: 0; height: 100vh; }
.brand { display: flex; align-items: center; gap: 10px; padding: 18px 18px 20px; color: #fff; text-decoration: none; }
.logo { background: #2f7cf6; border-radius: 6px; width: 30px; height: 30px; display: grid; place-items: center; font-weight: 600; }
.b1 { font-size: 15px; font-weight: 600; }
.b2 { font-size: 12px; color: #8d9aab; margin-top: 2px; }
nav { display: flex; flex-direction: column; gap: 2px; padding: 0 10px; }
nav a { display: flex; align-items: center; gap: 10px; color: #cfd8e3; text-decoration: none; padding: 10px 12px; border-radius: 6px; font-size: 14px; }
nav a:hover { background: rgba(255, 255, 255, 0.06); color: #fff; }
nav a.active { background: #2f7cf6; color: #fff; }
.org { font-size: 12px; color: #6f7d8f; padding: 16px 18px; }
.main { flex: 1; min-width: 0; }
.top { height: 56px; background: #fff; border-bottom: 1px solid var(--fa-border); display: flex; align-items: center; gap: 14px;
  padding: 0 24px; position: sticky; top: 0; z-index: 20; }
.crumb { font-size: 16px; font-weight: 600; min-width: 96px; }
.search { width: 280px; }
.spacer { flex: 1; }
.user { display: flex; align-items: center; gap: 8px; cursor: pointer; color: #303133; outline: none; }
.avatar { width: 28px; height: 28px; border-radius: 50%; background: #e8f1ff; color: #2f7cf6; display: grid; place-items: center; font-size: 13px; }
</style>
