import { createRouter, createWebHistory } from 'vue-router'
import Home from './views/Home.vue'
import Claims from './views/Claims.vue'
import ClaimDetail from './views/ClaimDetail.vue'
import QuickCheck from './views/QuickCheck.vue'
import NewClaim from './views/NewClaim.vue'
import Metrics from './views/Metrics.vue'
import Experiences from './views/Experiences.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: Home, meta: { title: '我的待办' } },
    { path: '/claims', component: Claims, meta: { title: '单据中心' } },
    { path: '/claims/:no', component: ClaimDetail, props: true, meta: { title: '单据详情' } },
    { path: '/quick', component: QuickCheck, meta: { title: '票据快检' } },
    { path: '/new', component: NewClaim, meta: { title: '新建报销单' } },
    { path: '/experiences', component: Experiences, meta: { title: '经验库' } },
    { path: '/metrics', component: Metrics, meta: { title: '运营看板' } },
  ],
  scrollBehavior: () => ({ top: 0 }),
})

router.afterEach((to) => {
  document.title = `${(to.meta.title as string) || ''} · 智能审单工作台`
})
