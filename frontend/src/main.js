import { createApp } from 'vue';
import naive from 'naive-ui';
import './styles/tokens.css';
import './styles/animation.css';
import './styles/icon-animations.css';
import './styles/page-transitions.css';
import './styles/button-animations.css';
import './styles/table-animations.css';
import './styles/form-validation.css';
import './styles/accessibility.css';
import './styles/global.css';
/* 响应式外壳：三档媒体查询与底部 Tab 样式，必须排在 global.css 之后 */
import './styles/layout-mobile.css';
/* 手机档卡片流共用样式（第二十九批），排在响应式外壳之后 */
import './styles/mobile-cards.css';
/* 手机档设置页 / 表单 / 抽屉（第三十批），排在最后以便覆盖基础宽度 */
import './styles/mobile-forms.css';
/* 手机档规则编辑器 / 全屏弹窗（第三十一批），覆盖三个双栏弹窗的嵌套滚动 */
import './styles/mobile-editor.css';

import App from './App.vue';
import router from './router';
import { createPinia } from 'pinia';

const app = createApp(App);
// naive-ui 全量注册（本项目体积小，按需引入的收益不抵维护成本；
// pro-naive-ui 的 ProDataTable 为命名导入，见各页面）
app.use(naive);
app.use(router);
app.use(createPinia());
app.mount('#app');
