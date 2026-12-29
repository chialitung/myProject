import { createRouter, createWebHistory } from 'vue-router';

const router = createRouter({
  history: createWebHistory(),
  routes: [
    { path: '/', name: 'home', component: () => import('./pages/V1HomePage.vue'), meta: { bare: true } },
    { path: '/board', name: 'board', component: () => import('./pages/BoardPage.vue'), meta: { bare: true } },
    { path: '/gantt', name: 'gantt', component: () => import('./pages/GanttPage.vue') },
    { path: '/library', name: 'library', component: () => import('./pages/LibraryPage.vue'), meta: { bare: true } },
    { path: '/meetings', name: 'meetings', component: () => import('./pages/MeetingsPage.vue'), meta: { bare: true } },
    { path: '/ai/material', name: 'ai-material', component: () => import('./pages/AiMaterialPage.vue'), meta: { bare: true } },
    { path: '/requirements', name: 'requirements', component: () => import('./pages/RequirementsPage.vue'), meta: { bare: true } },
    { path: '/reports', name: 'reports', component: () => import('./pages/ReportsPage.vue'), meta: { bare: true } },
    { path: '/settings', name: 'settings', component: () => import('./pages/SettingsPage.vue'), meta: { bare: true } },
    { path: '/dev/components', name: 'dev-components', component: () => import('./pages/DevComponentsPage.vue') },
    { path: '/:pathMatch(.*)*', name: 'not-found', component: () => import('./pages/NotFoundPage.vue') },
  ],
});

export default router;
