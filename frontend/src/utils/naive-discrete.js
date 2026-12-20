/* 全局消息/对话框：naive-ui Discrete API 封装
 *
 * 原 Antd 版本里 message 是全局 API（import { message } from 'ant-design-vue'）。
 * naive-ui 的 message 必须在组件树内 useMessage()，但表格/表单等十几处调用点
 * 都在 setup 之外的普通函数里直接使用，逐处改造侵入太大。
 * 这里用 createDiscreteApi 造一份「脱离组件树」的 message/dialog，
 * 页面侧继续保持 `import { message } from '@/utils/naive-discrete'` 的旧习惯。
 *
 * 注意：Discrete API 渲染在组件树之外，不会继承 App.vue 的 config-provider，
 * 因此这里必须自带主题：configProviderProps 传入响应式的 theme/overrides，
 * 深浅切换时消息浮层同步换肤（overrides 均为 var() 令牌，本体已自动翻转，
 * 此处主要是让 darkTheme 基础算法与品牌色字面量保持一致）。
 */
import { computed } from 'vue';
import { createDiscreteApi } from 'naive-ui';
import { useNaiveTheme } from '@/composables/naive-theme';

const { naiveTheme, naiveThemeOverrides } = useNaiveTheme();

const configProviderProps = computed(() => ({
  theme: naiveTheme.value,
  themeOverrides: naiveThemeOverrides.value,
}));

const { message, dialog, notification } = createDiscreteApi(
  ['message', 'dialog', 'notification'],
  { configProviderProps }
);

export { message, dialog, notification };
