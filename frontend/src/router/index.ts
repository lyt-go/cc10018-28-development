import { createRouter, createWebHistory } from 'vue-router'

import Overview from '@/views/Overview.vue'
import PipelineView from '@/views/PipelineView.vue'
import WorkbenchView from '@/views/WorkbenchView.vue'
import AbundanceImportView from '@/views/AbundanceImportView.vue'

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'overview', component: Overview },
    { path: '/pipeline', name: 'pipeline', component: PipelineView },
    { path: '/abundance-import', name: 'abundance-import', component: AbundanceImportView },
    { path: '/:moduleKey', name: 'module', component: WorkbenchView, props: true },
  ],
})

export default router
