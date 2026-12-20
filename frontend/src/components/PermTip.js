/* 权限提示包装组件（第十七批）
 *
 * 用途：模板场景下给「无权限的控件」加一段说明气泡，回答用户
 * 「为什么这个按钮点不动」——禁用而不解释，用户只会以为是坏掉了。
 *
 * 用法：
 *   <PermTip :allowed="canCreate" :text="tip('user:create')">
 *     <n-button :disabled="!canCreate" @click="openCreate">新建用户</n-button>
 *   </PermTip>
 *
 * 三条实现要点：
 *   1. **有权限时零包装**：直接把插槽内容渲染出去，DOM 与改造前完全一致，
 *      常态视觉零回归；只有缺权限时才多包一层 <span>。
 *   2. **必须包 span**：naive 的 tooltip 靠监听 trigger 元素自身的
 *      mouseenter 显示，而 disabled 的控件不派发任何鼠标事件，
 *      tooltip 永远不弹；span 作为触发点才能让提示正常出现。
 *   3. **手机档改为点击触发**（第三十批）：触屏没有 hover，提示必须能
 *      「点一下就看到」。配套 mobile-forms.css 让禁用控件 pointer-events:none，
 *      点击落到外层 span 上，避免 click 被 disabled 控件吞掉。
 *
 * render 函数（如表格 columns[].render）场景无法用组件插槽，
 * 对应实现见 Rules.vue / Users.vue 里的 wrapDisabled()。
 */
import { defineComponent, h, computed } from 'vue';
import { NTooltip } from 'naive-ui';
import { useViewport } from '@/composables/useViewport';

export const PermTip = defineComponent({
  name: 'PermTip',
  props: {
    /** 是否拥有该操作权限：false 显示提示，true 原样渲染 */
    allowed: { type: Boolean, required: true },
    /** 提示文案，统一由 utils/permission 的 permissionTip(code) 生成 */
    text: { type: String, default: '' },
  },
  setup(props, { slots }) {
    const { isMobile } = useViewport();
    const trigger = computed(() => (isMobile.value ? 'click' : 'hover'));
    const delay = computed(() => (isMobile.value ? 0 : 300));
    return () => {
      const inner = slots.default ? slots.default() : [];
      if (props.allowed) return inner;
      return h(
        NTooltip,
        { trigger: trigger.value, placement: 'top', delay: delay.value },
        {
          default: () => props.text,
          trigger: () => h('span', { class: 'perm-disabled-wrap' }, inner),
        }
      );
    };
  },
});

export default PermTip;
