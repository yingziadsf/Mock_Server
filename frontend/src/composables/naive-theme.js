/* ══════════════════════════════════════════════════════════════════
   Naive UI 主题桥接层（naive-ui-pro 重绘批次）
   ══════════════════════════════════════════════════════════════════

   职责：把 tokens.css 的设计令牌映射进 naive-ui 的 themeOverrides，
   使各页面组件与原 Antd 版本共享同一套「清新蓝」视觉体系。

   ⚠ 取值策略（重要，踩坑记录）：
   naive 在 JS 侧会对**颜色值**做 rgba/color 派生计算（focus 阴影、
   alert 边框、tag 底色等），seemly 的 rgba() 解析不了 'var(--x)'
   字符串，会直接抛 "[seemly/rgba]: Invalid color value" 并炸掉组件
   渲染。因此**所有颜色必须写死字面量**，按浅/深两套镜像 tokens.css
   的取值（改 tokens.css 时必须同步本文件，检索标记 SYNC-TOKENS）。
   只有 fontFamily / borderRadius 等「纯 CSS 值、不参与 JS 计算」的
   令牌可以引用 var()。

   消费方：
   - App.vue：n-config-provider :theme + :theme-overrides
   - utils/naive-discrete.js：createDiscreteApi 的 configProviderProps
   ══════════════════════════════════════════════════════════════════ */
import { computed } from 'vue';
import { darkTheme } from 'naive-ui';
import { useTheme } from '@/composables/useTheme';

/* SYNC-TOKENS：与 src/styles/tokens.css 严格同源，双主题各一份 */
const TOKENS = {
  light: {
    primary: '#2563EB',       /* --brand-600 交互色，白字 5.17:1 */
    primaryHover: '#1D4ED8',  /* --brand-700 */
    primaryPressed: '#1E40AF',/* --brand-800 */
    success: '#237804',       /* --success-text */
    warning: '#A85C00',       /* --warning-text */
    error: '#CF1322',         /* --error-text */
    info: '#1D4E89',          /* --info-text */
    textPrimary: '#1A1A2E',   /* --text-primary */
    textBody: '#333333',      /* --text-body */
    textSecondary: '#595959', /* --text-secondary */
    textTertiary: '#767676',  /* --text-tertiary */
    borderBase: '#D9DFEA',    /* --border-base */
    borderSplit: '#EEF1F6',   /* --border-split */
    bgPage: '#F4F7FC',        /* --bg-page */
    bgPageAlt: '#F7FAFD',     /* --bg-page-alt 斑马条纹 */
    bgContainer: '#FFFFFF',   /* --bg-container */
    bgHover: '#F0F5FF',       /* --bg-hover */
    bgElevated: '#FFFFFF',    /* --bg-elevated */
    navActiveText: '#FFFFFF', /* --nav-sider-item-active-text */
  },
  dark: {
    primary: '#7AA5F8',       /* 深色 --brand-600（提亮），配 --on-brand 深字 7.63:1 */
    primaryHover: '#9BC0FB',  /* 深色 --brand-700 */
    primaryPressed: '#5D93F0',/* 深色 --brand-500 */
    success: '#95DE64',
    warning: '#FFC069',
    error: '#FF7875',
    info: '#7AA5F8',
    textPrimary: '#E8E8E8',
    textBody: '#D4D4D4',
    textSecondary: '#A6A6A6',
    textTertiary: '#8C8C8C',
    borderBase: '#3A4356',
    borderSplit: '#2A3140',
    bgPage: '#131722',
    bgPageAlt: '#171C28',     /* --bg-page-alt 斑马条纹深色 */
    bgContainer: '#1B2130',
    bgHover: '#26334D',
    bgElevated: '#242C3F',
    navActiveText: '#14151C', /* 深色选中态文字（浅蓝底 + 深字 7.4:1） */
  },
};

const FONT = {
  fontFamily: 'var(--font-sans)',
  borderRadius: 'var(--radius-md)',
  borderRadiusSmall: 'var(--radius-sm)',
  fontWeightStrong: '600',
};

/** 组装某主题的完整 overrides；全部颜色为字面量（见头部说明） */
function buildOverrides(mode) {
  const t = TOKENS[mode];
  return {
    common: {
      ...FONT,
      primaryColor: t.primary,
      primaryColorHover: t.primaryHover,
      primaryColorPressed: t.primaryPressed,
      primaryColorSuppl: t.primary,
      successColor: t.success,
      warningColor: t.warning,
      errorColor: t.error,
      infoColor: t.info,
      textColorBase: t.textBody,
      textColor1: t.textPrimary,
      textColor2: t.textBody,
      textColor3: t.textSecondary,
      placeholderColor: t.textTertiary,
      borderColor: t.borderBase,
      dividerColor: t.borderSplit,
      hoverColor: t.bgHover,
      bodyColor: t.bgPage,
      cardColor: t.bgContainer,
      modalColor: t.bgElevated,
      popoverColor: t.bgElevated,
      tableColor: t.bgContainer,
      tableHeaderColor: t.bgElevated,
      inputColor: t.bgContainer,
      actionColor: t.bgContainer,
    },
    /* 侧边菜单三态（对齐第八批「清新蓝」导航配色，见 tokens.css 注释） */
    Menu: {
      color: 'transparent',
      borderRadius: 'var(--radius-sm)',
      itemTextColor: t.textBody,
      itemTextColorHover: mode === 'light' ? '#2563EB' : '#7AA5F8',
      itemTextColorActive: t.navActiveText,
      itemTextColorActiveHover: t.navActiveText,
      itemTextColorChildActive: mode === 'light' ? '#2563EB' : '#7AA5F8',
      itemIconColor: t.textBody,
      itemIconColorHover: mode === 'light' ? '#2563EB' : '#7AA5F8',
      itemIconColorActive: t.navActiveText,
      itemColorHover: mode === 'light' ? '#F0F5FF' : '#26334D',
      itemColorActive: t.primary,
      itemColorActiveHover: t.primary,
      itemColorActiveCollapsed: t.primary,
    },
    DataTable: {
      thColor: t.bgElevated,
      thTextColor: t.textPrimary,
      tdColor: t.bgContainer,
      tdColorStriped: t.bgPageAlt,
      tdTextColor: t.textBody,
      tdColorHover: t.bgHover,
      borderColor: t.borderSplit,
    },
    Card: {
      color: t.bgContainer,
      borderColor: t.borderSplit,
      borderRadius: 'var(--radius-lg)',
    },
    /* 输入类控件描边（夜间模式修复）：
       naive 深色主题下 Input / InternalSelection 的默认 border 是
       「1px solid #0000」（完全透明），输入框、搜索框、下拉选择器
       只剩底色没有轮廓，与浅色观感不一致。此处两主题统一显式描边，
       覆盖 n-input / n-input-number（peers Input）/ n-select 触发器等。 */
    Input: {
      border: `1px solid ${t.borderBase}`,
      borderHover: `1px solid ${t.primaryHover}`,
      borderFocus: `1px solid ${t.primaryHover}`,
      borderDisabled: `1px solid ${t.borderSplit}`,
    },
    InternalSelection: {
      border: `1px solid ${t.borderBase}`,
      borderHover: `1px solid ${t.primaryHover}`,
      borderActive: `1px solid ${t.primary}`,
      borderFocus: `1px solid ${t.primaryHover}`,
      borderDisabled: `1px solid ${t.borderSplit}`,
    },
    Dialog: {
      color: t.bgElevated,
    },
  };
}

const lightOverrides = buildOverrides('light');
const darkOverrides = buildOverrides('dark');

/** 实际生效主题（'light' | 'dark'）→ naive 的 theme 对象与 overrides */
export function useNaiveTheme() {
  const { resolved } = useTheme();
  const naiveTheme = computed(() => (resolved.value === 'dark' ? darkTheme : null));
  const naiveThemeOverrides = computed(() =>
    resolved.value === 'dark' ? darkOverrides : lightOverrides
  );
  return { naiveTheme, naiveThemeOverrides };
}
