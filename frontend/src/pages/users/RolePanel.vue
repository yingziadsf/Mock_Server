<template>
    <!-- 角色管理抽屉：角色卡片列表 + 卡片内联编辑（避免抽屉嵌套） -->
    <n-drawer v-model:show="show" placement="right" :width="drawerWidth">
      <n-drawer-content title="角色管理" closable>
        <div class="roles-toolbar">
          <span class="roles-hint">角色是权限的集合，用户可同时绑定多个角色</span>
          <PermTip :allowed="canUpdate" :text="tip('user:update')">
            <n-button size="small" type="primary" :disabled="!canUpdate" @click="startRoleCreate">
              <template #icon>
                <AnimatableIcon><PlusOutlined /></AnimatableIcon>
              </template>
              新建角色
            </n-button>
          </PermTip>
        </div>

        <div class="role-list">
          <!-- 新建卡：置顶显示 -->
          <div v-if="editingRoleId === 'new'" class="role-card role-card--editing">
            <n-form label-placement="top">
              <n-form-item label="角色名称" required>
                <n-input v-model:value="roleForm.name" maxlength="50" placeholder="如：运维" />
              </n-form-item>
              <n-form-item label="描述">
                <n-input v-model:value="roleForm.description" maxlength="200" placeholder="选填" />
              </n-form-item>
              <n-form-item label="权限">
                <n-checkbox-group v-model:value="roleForm.permissions">
                  <div class="perm-grid">
                    <n-checkbox
                      v-for="p in PERMISSION_LIST"
                      :key="p.code"
                      :value="p.code"
                      :label="p.label"
                    />
                  </div>
                </n-checkbox-group>
              </n-form-item>
            </n-form>
            <div class="role-card__actions">
              <n-button size="small" @click="editingRoleId = null">取消</n-button>
              <n-button
                size="small"
                type="primary"
                class="btn-save"
                :class="{ 'is-success': roleSaving === 'success' }"
                :loading="roleSaving === 'loading'"
                @click="saveRole"
              >
                <template #icon>
                  <CheckOutlined v-if="roleSaving === 'success'" />
                  <SaveOutlined v-else />
                </template>
                {{ roleSaving === 'success' ? '完成' : '保存' }}
              </n-button>
            </div>
          </div>

          <div v-for="role in roles" :key="role.id" class="role-card">
            <template v-if="editingRoleId === role.id">
              <n-form label-placement="top">
                <n-form-item label="角色名称" required>
                  <n-input v-model:value="roleForm.name" maxlength="50" />
                </n-form-item>
                <n-form-item label="描述">
                  <n-input v-model:value="roleForm.description" maxlength="200" placeholder="选填" />
                </n-form-item>
                <n-form-item label="权限">
                  <n-checkbox-group v-model:value="roleForm.permissions">
                    <div class="perm-grid">
                      <n-checkbox
                        v-for="p in PERMISSION_LIST"
                        :key="p.code"
                        :value="p.code"
                        :label="p.label"
                      />
                    </div>
                  </n-checkbox-group>
                </n-form-item>
              </n-form>
              <div class="role-card__actions">
                <n-button size="small" @click="editingRoleId = null">取消</n-button>
                <n-button
                size="small"
                type="primary"
                class="btn-save"
                :class="{ 'is-success': roleSaving === 'success' }"
                :loading="roleSaving === 'loading'"
                @click="saveRole"
              >
                <template #icon>
                  <CheckOutlined v-if="roleSaving === 'success'" />
                  <SaveOutlined v-else />
                </template>
                {{ roleSaving === 'success' ? '完成' : '保存' }}
              </n-button>
              </div>
            </template>
            <template v-else>
              <div class="role-card__head">
                <span class="role-card__name">{{ role.name }}</span>
                <span class="role-card__count">{{ role.user_count }} 人使用</span>
              </div>
              <div class="role-card__desc">{{ role.description || '暂无描述' }}</div>
              <div class="role-card__perms">
                <n-tag v-if="!role.permissions.length" size="small" :bordered="false">无权限</n-tag>
                <n-tag v-else-if="role.permissions.length === PERMISSION_LIST.length" size="small" type="success" :bordered="false">
                  全部权限
                </n-tag>
                <template v-else>
                  <n-tag v-for="code in role.permissions" :key="code" size="small" :bordered="false">
                    {{ PERMISSION_LABELS[code] || code }}
                  </n-tag>
                </template>
              </div>
              <div class="role-card__actions">
                <PermTip :allowed="canUpdate" :text="tip('user:update')">
                  <n-button text type="primary" size="small" :disabled="!canUpdate" @click="startRoleEdit(role)">编辑</n-button>
                </PermTip>
                <PermTip :allowed="canUpdate" :text="tip('user:update')">
                  <n-popconfirm :disabled="!canUpdate" @positive-click="removeRole(role)">
                    <template #trigger>
                      <n-button text type="error" size="small" :disabled="!canUpdate">删除</n-button>
                    </template>
                    确定删除角色「{{ role.name }}」吗？已绑定用户将自动解除。
                  </n-popconfirm>
                </PermTip>
              </div>
            </template>
          </div>

          <n-empty v-if="!roles.length && editingRoleId !== 'new'" description="还没有角色，点击右上角新建" />
        </div>
      </n-drawer-content>
    </n-drawer>

</template>

<script setup>
/* S24: 角色管理抽屉（从 Users.vue 抽出，自管角色 CRUD）。
   emit('updated') 通知父级刷新用户列表与角色下拉。 */
import { ref, reactive, watch, computed } from 'vue';
import { NButton, NPopconfirm, NTag, NCheckbox, NCheckboxGroup, NInput } from 'naive-ui';
import { PlusOutlined, EditOutlined, DeleteOutlined, CheckOutlined, CloseOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { usePermission } from '@/utils/permission';
import { PermTip } from '@/components/PermTip';
import AnimatableIcon from '@/components/AnimatableIcon.vue';
import { rolesApi, PERMISSION_LIST, PERMISSION_LABELS } from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';
import { useViewport } from '@/composables/useViewport';

const show = defineModel('show', { default: false });
const emit = defineEmits(['updated']);

/* 第三十批：手机档抽屉占满全屏（560px 在 375px 视口会横向裁切），
   断点口径统一走 useViewport，不再自维护 resize。 */
const { isMobile } = useViewport();
const drawerWidth = computed(() => (isMobile.value ? '100%' : 560));

const { can, tip } = usePermission();
const canUpdate = can('user:update');

const roles = ref([]);
const { state: roleSaving, run: runRoleSave } = useSaveButton();
const editingRoleId = ref(null); // null | 'new' | role id
const roleForm = reactive({ name: '', description: '', permissions: [] });

async function loadRoles() {
  try {
    const data = await rolesApi.list();
    roles.value = data.items;
  } catch (e) {
    notifyError(e, '角色加载失败');
  }
}

function startRoleCreate() {
  editingRoleId.value = 'new';
  Object.assign(roleForm, { name: '', description: '', permissions: [] });
}

function startRoleEdit(role) {
  editingRoleId.value = role.id;
  Object.assign(roleForm, {
    name: role.name,
    description: role.description || '',
    permissions: [...role.permissions],
  });
}

async function saveRole() {
  if (!roleForm.name.trim()) {
    message.error('角色名称不能为空');
    return;
  }
  try {
    await runRoleSave(async () => {
      const payload = {
        name: roleForm.name,
        description: roleForm.description,
        permissions: roleForm.permissions,
      };
      if (editingRoleId.value === 'new') {
        await rolesApi.create(payload);
        message.success('角色已创建');
      } else {
        await rolesApi.update(editingRoleId.value, payload);
        message.success('角色已更新');
      }
      editingRoleId.value = null;
      await loadRoles();
      emit('updated');
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

async function removeRole(role) {
  try {
    await rolesApi.remove(role.id);
    message.success('角色已删除');
    await loadRoles();
    emit('updated');
  } catch (e) {
    notifyError(e, '删除失败');
  }
}

// 打开时加载角色列表
watch(show, (v) => {
  if (v) {
    editingRoleId.value = null;
    loadRoles();
  }
});
</script>

<style scoped>
/* ── 角色管理抽屉 ───────────────────────────────────────────── */
.roles-toolbar {
  display: flex;
  align-items: center;
  justify-content: space-between;
  gap: var(--sp-3);
  margin-bottom: var(--sp-4);
}
.roles-hint {
  font-size: var(--fs-sm);
  color: var(--text-secondary);
}
.role-list {
  display: flex;
  flex-direction: column;
  gap: var(--sp-3);
}
.role-card {
  box-sizing: border-box;
  padding: var(--sp-4);
  border: 1px solid var(--border-split);
  border-radius: var(--radius-md);
  background: var(--bg-container);
}
.role-card--editing {
  border-color: var(--brand-300);
}
.role-card__head {
  display: flex;
  align-items: baseline;
  justify-content: space-between;
  gap: var(--sp-3);
}
.role-card__name {
  font-size: var(--fs-base);
  font-weight: 600;
  color: var(--text-primary);
}
.role-card__count {
  flex: 0 0 auto;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.role-card__desc {
  margin-top: var(--sp-1);
  font-size: var(--fs-sm);
  color: var(--text-secondary);
}
.role-card__perms {
  display: flex;
  flex-wrap: wrap;
  gap: var(--sp-1);
  margin-top: var(--sp-3);
}
.role-card__actions {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  margin-top: var(--sp-3);
  padding-top: var(--sp-3);
  border-top: 1px dashed var(--border-split);
}
.role-card--editing .role-card__actions {
  justify-content: flex-end;
  border-top: none;
  padding-top: 0;
}
</style>
