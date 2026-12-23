import { createRouter, createWebHistory } from 'vue-router';

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: () => import('./pages/V1HomePage.vue'), meta: { bare: true } },
    { path: '/board', name: 'board', component: () => import('./pages/BoardPage.vue') },
    { path: '/table', name: 'table', component: () => import('./pages/TablePage.vue') },
    { path: '/gantt', name: 'gantt', component: () => import('./pages/GanttPage.vue') },
    { path: '/graph', name: 'graph', component: () => import('./pages/GraphPage.vue') },
    { path: '/dashboard', name: 'dashboard', component: () => import('./pages/DashboardPage.vue') },
    { path: '/ai/material', name: 'ai-material', component: () => import('./pages/AiMaterialPage.vue') },
    { path: '/requirements', name: 'requirements', component: () => import('./pages/RequirementsPage.vue'), meta: { bare: true } },
    { path: '/reports', name: 'reports', component: () => import('./pages/ReportsPage.vue'), meta: { bare: true } },
    { path: '/settings', name: 'settings', component: () => import('./pages/SettingsPage.vue'), meta: { bare: true } },
    { path: '/dev/components', name: 'dev-components', component: () => import('./pages/DevComponentsPage.vue') },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('./pages/NotFoundPage.vue') },
  ],
});

export default router;
