import { createRouter, createWebHistory } from 'vue-router'
import Overview from './views/Overview.vue'
import Claims from './views/Claims.vue'
import ClaimDetail from './views/ClaimDetail.vue'

export const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', component: Overview, meta: { title: '概览' } },
    { path: '/claims', component: Claims, meta: { title: '单据' } },
    { path: '/claims/:no', component: ClaimDetail, props: true, meta: { title: '单据详情' } },
  ],
})

router.afterEach((to) => {
  document.title = `${(to.meta.title as string) || ''} · FinAudit 审单工作台`
})
