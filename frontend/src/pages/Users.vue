<template>
  <div class="page-view">
    <n-card class="page-card mobile-plain-card" :bordered="false">
      <div class="toolbar mobile-toolbar">
        <n-input
          v-model:value="keyword"
          placeholder="搜索用户编码 / 名称"
          style="width: 260px"
          clearable
          @keyup.enter="onSearchChangeNow"
          @clear="onSearchChangeNow"
          @update:value="onSearchChange"
        />
        <div class="spacer"></div>
        <!-- 角色管理本质是配置权限来源，仅超级管理员可操作 -->
        <PermTip :allowed="canGrant" text="仅超级管理员（admin）可管理角色与权限">
          <n-button secondary class="mtool-icon-btn" :disabled="!canGrant" @click="openRoles">
            <template #icon>
              <AnimatableIcon><TeamOutlined /></AnimatableIcon>
            </template>
            <span v-if="!isMobile">角色管理</span>
          </n-button>
        </PermTip>
        <PermTip :allowed="canCreate" :text="tip('user:create')">
          <n-button type="primary" class="mtool-icon-btn" :disabled="!canCreate" :title="'新建用户'" @click="openCreate">
            <template #icon>
              <AnimatableIcon><PlusOutlined /></AnimatableIcon>
            </template>
            <span v-if="!isMobile">新建用户</span>
          </n-button>
        </PermTip>
      </div>

      <!-- 首屏骨架屏，与规则管理页一致 -->
      <n-skeleton v-if="firstLoading" text :repeat="6" />
      <!-- 手机档：用户表格 → 卡片流（第二十九批 + 第三十二批，无限滚动） -->
      <MobileCardList
        v-else-if="isMobile"
        :items="mobItems"
        :loading="mobLoading"
        :failed="mobFailed"
        :has-more="mobHasMore"
        :show-more="false"
        :actions-width="128"
        :empty-text="keyword ? '没有匹配的用户' : '还没有其他用户'"
        :card-label="(row) => '查看用户 ' + (row.display_name || row.username)"
        @activate="openUserCard"
        @load-more="onMobLoadMore"
      >
        <template #empty-extra>
          <n-button v-if="!keyword" type="primary" :disabled="!canCreate" @click="openCreate">
            新建第一个用户
          </n-button>
        </template>
        <template #card="{ item }">
          <div class="mcard">
            <div class="mcard__top">
              <span class="mcard__avatar" aria-hidden="true">
                <img v-if="item.avatar" :src="item.avatar" alt="" />
                <template v-else>{{ avatarText(item.display_name || item.username) }}</template>
              </span>
              <span class="mcard__title" :title="item.display_name || item.username">{{ item.display_name || item.username }}</span>
              <span v-if="item.is_superadmin" class="mcard__tag mcard__tag--get">超管</span>
            </div>
            <div class="mcard__desc">
              @{{ item.username }} · {{ (item.roles || []).length ? item.roles.join(' / ') : '未分配角色' }}
            </div>
            <div class="mcard__meta">
              <span>{{ (item.permissions || []).length }} 项权限</span>
              <span class="spacer"></span>
              <span class="mcard__time">{{ formatTime(item.created_at) }}</span>
            </div>
          </div>
        </template>
        <template #actions="{ item }">
          <button
            type="button"
            class="swipe-action"
            :disabled="!canUpdate"
            :title="!canUpdate ? tip('user:update') : '编辑该用户'"
            aria-label="编辑该用户"
            @click="openEdit(item)"
          >编辑</button>
          <button
            type="button"
            class="swipe-action swipe-action--delete"
            :disabled="!canDeleteRow(item)"
            :title="deleteReason(item)"
            aria-label="删除该用户"
            @click="askDelete(item)"
          >删除</button>
        </template>
      </MobileCardList>
      <ProDataTable
        v-else
        :key="tableKey"
        class="user-table"
        :columns="mergedColumns"
        :data="users"
        :loading="loading && !firstLoading"
        :pagination="paginationProp"
        :scroll-x="scrollX"
        :table-layout="tableLayout"
        :scrollbar-props="scrollbarProps"
        :on-unstable-column-resize="onColumnResize"
        remote
        :row-key="(row) => row.id"
        size="medium"
        striped
        @dblclick="resetColumnWidths"
      >
        <template #empty>
          <n-empty :description="keyword ? '没有匹配的用户' : '还没有其他用户'">
            <template #extra>
              <PermTip v-if="!keyword" :allowed="canCreate" :text="tip('user:create')">
                <n-button type="primary" :disabled="!canCreate" @click="openCreate">
                  <template #icon>
                    <AnimatableIcon><PlusOutlined /></AnimatableIcon>
                  </template>
                  新建第一个用户
                </n-button>
              </PermTip>
            </template>
          </n-empty>
        </template>
      </ProDataTable>
    </n-card>

    <!-- 新增 / 编辑用户悬浮弹窗：编辑态头像区置顶 -->
    <n-modal
      v-model:show="userModalShow"
      preset="card"
      :title="isEdit ? '编辑用户' : '新建用户'"
      class="user-modal"
      :style="{ width: isMobile ? '94vw' : '560px', maxWidth: '94vw' }"
      :mask-closable="false"
      :bordered="false"
    >
      <n-form
        ref="userFormRef"
        :model="userForm"
        :rules="userRules"
        label-placement="top"
        class="user-form"
      >
        <!-- 头像上传：仅编辑态提供（新建用户先落库拿到 id 再传），置于表单最上方 -->
        <n-form-item v-if="isEdit" label="头像" class="avatar-field">
          <div class="avatar-editor">
            <span class="avatar-editor__preview" aria-hidden="true">
              <img v-if="userForm.avatar" :src="userForm.avatar" alt="" />
              <template v-else>{{ avatarText(userForm.display_name || userForm.username) }}</template>
            </span>
            <div class="avatar-editor__actions">
              <n-upload
                :show-file-list="false"
                :custom-request="customUpload"
                accept="image/png,image/jpeg,image/gif,image/webp,image/bmp"
              >
                <n-button size="small" secondary type="primary">上传头像</n-button>
              </n-upload>
              <n-button
                v-if="userForm.avatar"
                size="small"
                quaternary
                type="error"
                @click="handleRemoveAvatar"
              >
                移除
              </n-button>
              <span class="avatar-editor__hint">PNG / JPG / GIF / WebP，不超过 2MB</span>
            </div>
          </div>
        </n-form-item>
        <p v-if="isEdit && editingIsSuperadmin && canGrant" class="modal-hint">
          超级管理员拥有除终端外的全部权限；「使用 Web 终端」须在下方直接权限中显式勾选授权后方可使用。
        </p>
        <p v-if="!canGrant" class="modal-hint">
          角色与直接权限的授予仅超级管理员（admin）可操作；你可以修改用户名称与密码。
        </p>
        <n-form-item label="用户编码（登录账号）" path="username">
          <n-input
            v-model:value="userForm.username"
            :disabled="isEdit"
            placeholder="2-50 位字母、数字、下划线或中划线，如 zhangsan"
          />
        </n-form-item>
        <n-form-item label="用户名称" path="display_name">
          <n-input
            v-model:value="userForm.display_name"
            maxlength="50"
            placeholder="选填；展示在右上角用户信息区，未设置时显示用户编码"
          />
        </n-form-item>
        <n-form-item :label="isEdit ? '重置密码' : '登录密码'" path="password">
          <n-input
            v-model:value="userForm.password"
            type="password"
            show-password-on="click"
            :placeholder="isEdit ? '留空则不修改密码' : '至少 6 位'"
          />
        </n-form-item>
        <template v-if="canGrant">
          <n-form-item label="角色" path="role_ids">
            <n-select
              v-model:value="userForm.role_ids"
              multiple
              filterable
              :options="roleOptions"
              placeholder="选择要绑定的角色（可选多个）"
            />
          </n-form-item>
          <n-form-item label="直接权限（不依赖角色）" path="direct_permissions">
            <n-checkbox-group v-model:value="userForm.direct_permissions">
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
        </template>
      </n-form>
      <template #footer>
        <div class="user-modal__footer">
          <n-button @click="userModalShow = false">取消</n-button>
          <n-button
            type="primary"
            class="btn-save"
            :class="{ 'is-success': saving === 'success' }"
            :loading="saving === 'loading'"
            @click="saveUser"
          >
            <template #icon>
              <CheckOutlined v-if="saving === 'success'" />
              <SaveOutlined v-else />
            </template>
            {{ saving === 'success' ? '完成' : '保存' }}
          </n-button>
        </div>
      </template>
    </n-modal>

    <!-- 删除二次确认（手机档左滑操作） -->
    <n-modal
      preset="dialog"
      :show="!!pendingDelete"
      :style="{ maxWidth: '92vw' }"
      title="删除用户"
      positive-text="删除"
      negative-text="取消"
      @update:show="(v) => { if (!v) cancelDelete(); }"
      @positive-click="confirmDelete"
    >
      <span v-if="pendingDelete">确定删除用户「{{ pendingDelete.display_name || pendingDelete.username }}」吗？</span>
    </n-modal>

    <!-- S24: 角色管理抽屉已抽为 RolePanel.vue -->
    <RolePanel v-model:show="rolesDrawerShow" @updated="onRolesUpdated" />
  </div>
</template>

<script setup>
import RolePanel from './users/RolePanel.vue';
import { ref, reactive, computed, onMounted, watch, h } from 'vue';
import {
  NButton, NCheckbox, NEmpty, NForm, NFormItem, NInput, NModal, NPopconfirm, NPopover,
  NSpace, NTag, NTooltip, NUpload,
} from 'naive-ui';
import {
  PlusOutlined, EditOutlined, DeleteOutlined, TeamOutlined,
  SaveOutlined, CheckOutlined,
} from '@vicons/antd';
import { ProDataTable } from 'pro-naive-ui';
import { message } from '@/utils/naive-discrete';
import { notifyError } from '@/utils/notice';
import { usePermission, wrapDisabled } from '@/utils/permission';
import { PermTip } from '@/components/PermTip';

import AnimatableIcon from '@/components/AnimatableIcon.vue';
import { useAuthStore } from '@/store/auth';
import { avatarText } from '@/utils/avatar';
import {
  PERMISSION_LIST, PERMISSION_LABELS, usersApi, rolesApi,
} from '@/api';
import { useSaveButton } from '@/composables/useSaveButton';
import { useResizableColumns } from '@/composables/useResizableColumns';
import { useViewport } from '@/composables/useViewport';
import { useInfiniteMobile } from '@/composables/useInfiniteMobile';
import MobileCardList from '@/components/MobileCardList.vue';

const authStore = useAuthStore();
const { isMobile } = useViewport();
/* 第三十二批：移动端用户列表改为无限滚动（滑到底自动加载更多），不再分页。 */
const {
  items: mobItems, loading: mobLoading, failed: mobFailed, hasMore: mobHasMore,
  loadMore: mobLoadMore, refresh: mobRefresh,
} = useInfiniteMobile(
  (page, size) => usersApi.list({ page, size, keyword: keyword.value || undefined }),
  (e) => notifyError(e, '加载失败')
);
function onMobLoadMore() { mobFailed.value = false; mobLoadMore(); }

const pendingDelete = ref(null);

const loading = ref(false);
/** 仅首次加载为 true，用于决定是否显示骨架屏 */
const firstLoading = ref(true);
const users = ref([]);
const keyword = ref('');
const pagination = reactive({ current: 1, pageSize: 10, total: 0 });

/* ── 当前登录者的操作权限（第十七批：无权限则禁用控件并说明原因） ──
   权限判定统一走 utils/permission（超管兜底 + 数组 OR 语义），
   按钮文案由 permissionTip 生成，与后端 403 detail 同构。 */
const { can, tip, isSuperadmin } = usePermission();
const meId = computed(() => authStore.user?.id);
const canCreate = can('user:create');
const canUpdate = can('user:update');
const canDelete = can('user:delete');
/* 权限授予（角色分配 / 直接授权）仅超级管理员可操作——与后端
   ensure_grantable_* 同口径。非 admin 即使有 user:update 也只能改
   用户名称/密码，不能给自己或他人添加权限。 */
const canGrant = isSuperadmin;

/* ── 用户表格列 ───────────────────────────────────────────────
   结构与规则管理页对齐（render 单元格 + medium 密度 + 居中数值列）。
   注意：render 产出的 DOM 无 data-v，样式必须放非 scoped 块（页尾）。 */
function renderPermTags(codes, max = 2) {
  const labels = codes.map((c) => PERMISSION_LABELS[c] || c);
  const shown = labels.slice(0, max);
  const rest = labels.slice(max);
  const nodes = shown.map((l) =>
    h(NTag, { size: 'small', bordered: false, class: 'perm-tag' }, { default: () => l })
  );
  if (rest.length) {
    nodes.push(
      h(NPopover, { trigger: 'hover', placement: 'top' }, {
        trigger: () => h('span', { class: 'more-tag', tabindex: '0' }, `+${rest.length}`),
        default: () =>
          h('div', { class: 'perm-popover' },
            labels.map((l) => h('div', { key: l, class: 'perm-popover__item' }, l))),
      })
    );
  }
  return h('div', { class: 'tag-row' }, nodes);
}

function renderRoleTags(roleNames, max = 2) {
  const shown = roleNames.slice(0, max);
  const rest = roleNames.slice(max);
  const nodes = shown.map((n) =>
    h(NTag, { size: 'small', bordered: true }, { default: () => n })
  );
  if (rest.length) {
    nodes.push(
      h(NPopover, { trigger: 'hover', placement: 'top' }, {
        trigger: () => h('span', { class: 'more-tag', tabindex: '0' }, `+${rest.length}`),
        default: () =>
          h('div', { class: 'perm-popover' },
            roleNames.map((n) => h('div', { key: n, class: 'perm-popover__item' }, n))),
      })
    );
  }
  return h('div', { class: 'tag-row' }, nodes);
}

/** 用户列：头像 + 名称/编码两行。头像回退规则与右上角一致（avatarText） */
function renderUserCell(row) {
  const name = row.display_name || row.username;
  return h('div', { class: 'user-cell' }, [
    h('span', { class: 'user-cell__avatar', 'aria-hidden': 'true' }, [
      row.avatar
        ? h('img', { src: row.avatar, alt: '' })
        : avatarText(name),
    ]),
    h('span', { class: 'user-cell__meta' }, [
      h('span', { class: 'user-cell__name', title: name }, name),
      h('span', { class: 'user-cell__code', title: `用户编码：${row.username}` }, `@${row.username}`),
    ]),
  ]);
}

const columns = computed(() => [
  {
    title: '用户',
    key: 'username',
    minWidth: 200,
    resizable: true,
    render: renderUserCell,
  },
  {
    title: '角色',
    key: 'roles',
    width: 200,
    minWidth: 140,
    resizable: true,
    render(row) {
      if (row.is_superadmin) {
        return h(NTag, { size: 'small', type: 'primary', bordered: true }, { default: () => '超级管理员' });
      }
      if (!row.roles.length) return h('span', { class: 'cell-muted' }, '未分配');
      return renderRoleTags(row.roles);
    },
  },
  {
    title: '权限',
    key: 'permissions',
    minWidth: 180,
    resizable: true,
    render(row) {
      // 超管也展示「实际授予」的权限（terminal:use 须显式授权，不再显示「全部权限」，
      // 便于 admin 直观看到终端权限是否已添加）；角色列另有「超级管理员」标识。
      if (!row.permissions.length) return h('span', { class: 'cell-muted' }, '无');
      return renderPermTags(row.permissions);
    },
  },
  {
    title: '创建时间',
    key: 'created_at',
    width: 170,
    minWidth: 130,
    resizable: true,
    render: (row) => h('span', { class: 'cell-time' }, formatTime(row.created_at)),
  },
  {
    title: '操作',
    key: 'actions',
    width: 110,
    align: 'center',
    fixed: 'right',
    render(row) {
      const canEditRow = canUpdate.value;
      const canDeleteRow = canDelete.value && !row.is_superadmin && row.id !== meId.value;
      /* 禁用原因分三类：缺权限 / 目标是超管 / 目标是自己，取值优先级即为
         「当前挡路的那一条」。一律「可见但禁用 + 悬停说明原因」而不隐藏——
         按钮凭空消失会让用户以为系统缺少该功能，而不是自己没权限。 */
      let deleteTip = '删除';
      if (!canDelete.value) deleteTip = tip('user:delete');
      else if (row.is_superadmin) deleteTip = '超级管理员不可删除';
      else if (row.id === meId.value) deleteTip = '不能删除当前登录账号';

      return h(NSpace, { size: 4, wrap: false, justify: 'center' }, {
        default: () => [
          h(NTooltip, null, {
            default: () => (canEditRow ? '编辑' : tip('user:update')),
            trigger: () =>
              wrapDisabled(!canEditRow, h(NButton, {
                text: true, type: 'primary', size: 'small',
                disabled: !canEditRow,
                onClick: () => openEdit(row),
              }, {
                icon: () => h(AnimatableIcon, null, { default: () => h(EditOutlined) }),
              })),
          }),
          h(NPopconfirm, { disabled: !canDeleteRow, onPositiveClick: () => handleDelete(row) }, {
            default: () => `确定删除用户「${row.display_name || row.username}」吗？`,
            trigger: () =>
              h(NTooltip, null, {
                default: () => deleteTip,
                trigger: () =>
                  wrapDisabled(!canDeleteRow, h(NButton, {
                    text: true, type: 'error', size: 'small',
                    disabled: !canDeleteRow,
                  }, {
                    icon: () => h(AnimatableIcon, null, { default: () => h(DeleteOutlined) }),
                  })),
              }),
          }),
        ],
      });
    },
  },
]);

/* ── 列宽拖动治理（第二十四批，见 composables/useResizableColumns.js）───
   拖动某列时其他列宽度保持不动；总宽超出容器时出现横向滚动条。 */
const {
  mergedColumns,
  scrollX,
  tableLayout,
  scrollbarProps,
  tableKey,
  onColumnResize,
  resetColumnWidths,
} = useResizableColumns(columns, { minScrollX: 940 });

function formatTime(value) {
  if (!value) return '-';
  return String(value).replace('T', ' ').slice(0, 19);
}

/* ── 远程分页（naive 回调驱动，同 Rules 页） ─────────────────── */
const paginationProp = computed(() => ({
  page: pagination.current,
  pageSize: pagination.pageSize,
  itemCount: pagination.total,
  showSizePicker: true,
  pageSizes: [10, 20, 50],
  onChange: (page) => {
    pagination.current = page;
    reload();
  },
  onUpdatePageSize: (pageSize) => {
    pagination.pageSize = pageSize;
    pagination.current = 1;
    reload();
  },
}));

async function reload(page) {
  if (page) pagination.current = page;
  loading.value = true;
  try {
    const data = await usersApi.list({
      page: pagination.current,
      size: pagination.pageSize,
      keyword: keyword.value || undefined,
    });
    users.value = data.items;
    pagination.total = data.total;
  } catch (e) {
    notifyError(e, '加载失败');
  } finally {
    loading.value = false;
    firstLoading.value = false;
  }
}

let searchTimer = null;
function onSearchChange() {
  clearTimeout(searchTimer);
  searchTimer = setTimeout(() => {
    if (isMobile.value) mobRefresh();
    else reload(1);
  }, 300);
}
/** 回车 / 清空：立即触发（不走防抖），移动端重置无限滚动列表，桌面走远程分页 */
function onSearchChangeNow() {
  if (isMobile.value) mobRefresh();
  else reload(1);
}

/* ── 用户弹窗（新增 / 编辑，悬浮 modal） ─────────────────────── */
const userModalShow = ref(false);
const { state: saving, run: runUserSave } = useSaveButton();
const userFormRef = ref(null);
const isEdit = ref(false);
const editingIsSuperadmin = ref(false);
const userForm = reactive({
  id: null,
  username: '',
  display_name: '',
  password: '',
  role_ids: [],
  direct_permissions: [],
  avatar: null,
});

const userRules = computed(() => ({
  username: [
    { required: true, message: '请输入用户编码', trigger: 'blur' },
    {
      pattern: /^[A-Za-z0-9_-]{2,50}$/,
      message: '仅支持 2-50 位字母、数字、下划线或中划线',
      trigger: 'blur',
    },
  ],
  password: isEdit.value
    ? []
    : [
        { required: true, message: '请输入登录密码', trigger: 'blur' },
        { min: 6, message: '密码至少 6 位', trigger: 'blur' },
      ],
}));

const roleOptions = computed(() => roles.value.map((r) => ({ label: r.name, value: r.id })));

function openCreate() {
  isEdit.value = false;
  editingIsSuperadmin.value = false;
  Object.assign(userForm, {
    id: null, username: '', display_name: '', password: '',
    role_ids: [], direct_permissions: [], avatar: null,
  });
  userModalShow.value = true;
}

/* ── 手机卡片交互（第二十九批） ───────────────────────────────────── */
function openUserCard(row) {
  if (!canUpdate.value) {
    message.warning(tip('user:update'));
    return;
  }
  openEdit(row);
}
/* 卡片流分页（桌面档保留） */
function goPage(page) {
  pagination.current = page;
  reload();
}
function canDeleteRow(row) {
  return canDelete.value && !row.is_superadmin && row.id !== meId.value;
}
function deleteReason(row) {
  if (!canDelete.value) return tip('user:delete');
  if (row.is_superadmin) return '超级管理员不可删除';
  if (row.id === meId.value) return '不能删除当前登录账号';
  return '删除该用户';
}
function askDelete(row) { pendingDelete.value = row; }
function cancelDelete() { pendingDelete.value = null; }
async function confirmDelete() {
  const row = pendingDelete.value;
  pendingDelete.value = null;
  if (row) await handleDelete(row);
}

function openEdit(row) {
  isEdit.value = true;
  editingIsSuperadmin.value = !!row.is_superadmin;
  Object.assign(userForm, {
    id: row.id,
    username: row.username,
    display_name: row.display_name || '',
    password: '',
    role_ids: [...(row.role_ids || [])],
    direct_permissions: [...(row.direct_permissions || [])],
    avatar: row.avatar || null,
  });
  userModalShow.value = true;
}

async function saveUser() {
  try {
    await userFormRef.value?.validate();
  } catch {
    return;
  }
  /* 编辑态密码留空 = 不修改；填了则校验长度 */
  if (isEdit.value && userForm.password && userForm.password.length < 6) {
    message.error('重置密码至少 6 位');
    return;
  }
  try {
    await runUserSave(async () => {
      if (isEdit.value) {
        const payload = { display_name: userForm.display_name };
        // 角色/直接权限仅超管可提交（非 admin 后端也会 403，前端先行省略）
        if (canGrant.value) {
          payload.role_ids = userForm.role_ids;
          payload.direct_permissions = userForm.direct_permissions;
        }
        if (userForm.password) payload.password = userForm.password;
        await usersApi.update(userForm.id, payload);
        message.success('用户已更新');
      } else {
        const payload = {
          username: userForm.username,
          password: userForm.password,
          display_name: userForm.display_name,
        };
        if (canGrant.value) {
          payload.role_ids = userForm.role_ids;
          payload.direct_permissions = userForm.direct_permissions;
        }
        await usersApi.create(payload);
        message.success('用户已创建');
      }
      userModalShow.value = false;
      /* 改的是自己：刷新全局用户信息（右上角名称/头像/菜单权限即时生效） */
      if (isEdit.value && userForm.id === meId.value) {
        authStore.fetchMe().catch(() => {});
      }
      reload();
    });
  } catch (e) {
    notifyError(e, '保存失败');
  }
}

async function handleDelete(row) {
  try {
    await usersApi.remove(row.id);
    message.success(`用户 ${row.username} 已删除`);
  } catch (e) {
    notifyError(e, '删除失败');
  }
  if (isMobile.value) mobRefresh();
  else reload();
}

/* ── 头像上传 / 移除（仅编辑抽屉内） ─────────────────────────── */
async function customUpload({ file, onFinish, onError }) {
  try {
    const fd = new FormData();
    fd.append('file', file.file);
    const updated = await usersApi.uploadAvatar(userForm.id, fd);
    userForm.avatar = updated.avatar;
    message.success('头像已更新');
    if (updated.id === meId.value) authStore.fetchMe().catch(() => {});
    reload();
    onFinish?.();
  } catch (e) {
    notifyError(e, '上传失败');
    onError?.();
  }
}

async function handleRemoveAvatar() {
  try {
    const updated = await usersApi.removeAvatar(userForm.id);
    userForm.avatar = updated.avatar;
    message.success('头像已移除');
    if (updated.id === meId.value) authStore.fetchMe().catch(() => {});
    reload();
  } catch (e) {
    notifyError(e, '操作失败');
  }
}

/* ── S24: 角色管理抽屉已抽为 RolePanel.vue ──────────────────── */
const rolesDrawerShow = ref(false);
const roles = ref([]);

function openRoles() {
  rolesDrawerShow.value = true;
}

async function loadRoles() {
  try {
    const data = await rolesApi.list();
    roles.value = data.items;
  } catch (e) {
    notifyError(e, '角色加载失败');
  }
}

function onRolesUpdated() {
  /* 角色权限变化会反映到用户列表的「权限」列，同步刷新 */
  loadRoles();
  reload();
}

/* 首屏加载（S24 拆分 RolePanel 时曾误删，第二十四批恢复：
   缺了这段表格会永远停在骨架屏） */
onMounted(() => {
  if (isMobile.value) {
    mobRefresh().then(() => { firstLoading.value = false; });
  } else {
    reload();
  }
  /* 预拉角色列表：编辑弹窗里的角色下拉即开即用 */
  loadRoles();
});

/* 视口跨过 767px 断点（第三十七批修复）：表格（users）与卡片流（mobItems）
   是两套数据模型，此前只在 onMounted 按当时档位拉过一次——换档后另一套
   恒为空，列表不展示数据。换档时按新档位重拉（骨架屏过渡）。 */
watch(isMobile, async () => {
  firstLoading.value = true;
  if (isMobile.value) await mobRefresh();
  else await reload();
  firstLoading.value = false;
});

</script>

<style>
/* 注意：本页样式不能加 scoped —— 表格单元格经 columns[].render() 渲染，
   vnode 归属于 n-data-table 的渲染上下文，不会携带本组件的 data-v 属性。
   类名均带页面语义前缀（user- / role- / perm- / avatar-editor-），全局化无泄漏风险。 */

/* ── 用户列：头像 + 两行文本 ─────────────────────────────────── */
.user-cell {
  display: flex;
  align-items: center;
  gap: var(--sp-3);
  min-width: 0;
}
.user-cell__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 32px;
  height: 32px;
  border-radius: 50%;
  background: var(--brand-600);
  color: var(--on-brand);
  font-size: var(--fs-sm);
  font-weight: 600;
  overflow: hidden;
}
.user-cell__avatar img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.user-cell__meta {
  display: flex;
  flex-direction: column;
  gap: 1px;
  min-width: 0;
}
.user-cell__name {
  font-weight: 600;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.user-cell__code {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}

/* 弱化占位（未分配 / 无权限 / 空操作列） */
.cell-muted {
  color: var(--text-tertiary);
}

/* ── 标签行与 +n 折叠 ───────────────────────────────────────── */
.tag-row {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-1);
}
.perm-tag {
  margin-right: 0;
}
.more-tag {
  display: inline-flex;
  align-items: center;
  height: 22px;
  padding: 0 var(--sp-2);
  border-radius: var(--radius-sm);
  background: var(--bg-hover);
  color: var(--text-secondary);
  font-size: var(--fs-xs);
  cursor: default;
  white-space: nowrap;
}
.perm-popover {
  display: flex;
  flex-direction: column;
  gap: var(--sp-1);
  max-width: 220px;
}
.perm-popover__item {
  font-size: var(--fs-sm);
  white-space: nowrap;
}

/* 操作列固定右侧的底色遮挡（同规则页） */
.user-table .n-data-table-td--fixed-right,
.user-table .n-data-table-th--fixed-right {
  background: var(--bg-container);
}

/* ── 用户弹窗表单 ───────────────────────────────────────────── */
.modal-hint {
  margin: 0 0 var(--sp-3);
  padding: var(--sp-2) var(--sp-3);
  border-radius: var(--radius-sm);
  background: var(--info-bg);
  color: var(--info-text);
  font-size: var(--fs-sm);
}
.perm-grid {
  display: grid;
  grid-template-columns: repeat(2, minmax(0, 1fr));
  gap: var(--sp-2) var(--sp-4);
  width: 100%;
}

/* 弹窗内头像区置顶：去掉首个表单项的上边距，预览稍大更醒目 */
.user-modal .avatar-field {
  margin-bottom: var(--sp-4);
}
.user-modal .avatar-field .n-form-item-blank {
  margin-top: 2px;
}
.user-modal__footer {
  display: flex;
  justify-content: flex-end;
  gap: var(--sp-2);
}

/* 头像编辑区：预览 + 操作 */
.avatar-editor {
  display: flex;
  align-items: center;
  gap: var(--sp-4);
  width: 100%;
}
.avatar-editor__preview {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 56px;
  height: 56px;
  border-radius: 50%;
  background: var(--brand-600);
  color: var(--on-brand);
  font-size: var(--fs-lg);
  font-weight: 600;
  overflow: hidden;
  box-shadow: var(--shadow-sm);
}
.avatar-editor__preview img {
  display: block;
  width: 100%;
  height: 100%;
  object-fit: cover;
}
.avatar-editor__actions {
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: var(--sp-2);
}
.avatar-editor__hint {
  width: 100%;
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}

</style>
