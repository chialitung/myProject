import { createApp } from 'vue';
import { createPinia } from 'pinia';
import './styles/tokens.css';
import './styles/themes.css';
import './styles/motion.css';
import './styles/base.css';
import './styles/v1/theme.css';
import './styles/v1/ui.css';
import './styles/v1/settings.css';
import './styles/v1/board.css';
import './styles/v1/rich-text.css';
import './styles/v1/overrides.css';
import './styles/materials.css';
import App from './App.vue';
import router from './router';
import { vSafeHtml } from './directives/safeHtml';
import { useSessionStore } from './stores/session';

const app = createApp(App);
const pinia = createPinia();
app.use(pinia);
app.use(router);
app.directive('safe-html', vSafeHtml);

const session = useSessionStore(pinia);
session.setTheme(session.theme);

app.mount('#app');
