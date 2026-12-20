<template>
  <n-modal
    :show="show"
    preset="card"
    size="small"
    :title="`分享会话${session ? ' · ' + session.name : ''}`"
    class="term-share-modal"
    :bordered="false"
    :segmented="{ content: true, footer: true }"
    @update:show="(v) => emit('update:show', v)"
  >
    <p class="term-share-tip">
      <ShareAltOutlined class="term-share-tip__icon" />
      被分享者可看到并连接该会话，但不能编辑、删除或再分享；凭据不会泄露给对方。
      对方需拥有「使用 Web 终端」权限才能连接。
    </p>

    <n-input
      v-model:value="keyword"
      size="small"
      placeholder="搜索用户名称 / 编码…"
      clearable
      class="term-share-search"
    >
      <template #prefix><SearchOutlined class="term-share-search__icon" /></template>
    </n-input>

    <n-spin :show="loading" size="small">
      <div class="term-share-list">
        <n-checkbox-group v-model:value="selected">
          <label
            v-for="u in filtered"
            :key="u.id"
            class="term-share-row"
            :class="{ 'is-checked': selected.includes(u.id) }"
          >
            <n-checkbox :value="u.id" class="term-share-row__check" />
            <span class="term-share-row__avatar" aria-hidden="true">{{ avatarText(u.display_name) }}</span>
            <span class="term-share-row__meta">
              <span class="term-share-row__name">{{ u.display_name }}</span>
              <span class="term-share-row__code">@{{ u.username }}</span>
            </span>
            <n-tag
              size="small"
              :bordered="false"
              :type="u.has_terminal ? 'success' : 'warning'"
              class="term-share-row__tag"
            >
              {{ u.has_terminal ? '已有终端权限' : '无终端权限' }}
            </n-tag>
          </label>
        </n-checkbox-group>
        <div v-if="!loading && !filtered.length" class="term-share-empty">
          {{ keyword ? '没有匹配的用户' : '没有其他用户可分享' }}
        </div>
      </div>
    </n-spin>

    <template #footer>
      <div class="term-share-footer">
        <span class="term-share-footer__count">已选 {{ selected.length }} 人</span>
        <span class="term-share-footer__grow"></span>
        <n-button size="small" quaternary @click="emit('update:show', false)">取消</n-button>
        <n-button size="small" type="primary" :loading="saving" @click="submit">
          {{ selected.length ? '保存分享' : '取消全部分享' }}
        </n-button>
      </div>
    </template>
  </n-modal>
</template>

<script setup>
import { computed, ref, watch } from 'vue';
import { SearchOutlined, ShareAltOutlined } from '@vicons/antd';
import { message } from '@/utils/naive-discrete';
import { avatarText } from '@/utils/avatar';
import { terminalApi } from '@/api';
import { useTerminalStore } from '@/store/terminal';

const props = defineProps({
  show: { type: Boolean, default: false },
  session: { type: Object, default: null },
});
const emit = defineEmits(['update:show', 'saved']);

const store = useTerminalStore();
const loading = ref(false);
const saving = ref(false);
const keyword = ref('');
const candidates = ref([]);
const selected = ref([]);

const filtered = computed(() => {
  const kw = keyword.value.trim().toLowerCase();
  if (!kw) return candidates.value;
  return candidates.value.filter((u) =>
    (u.display_name || '').toLowerCase().includes(kw)
    || (u.username || '').toLowerCase().includes(kw));
});

watch(() => props.show, async (open) => {
  if (!open || !props.session) return;
  keyword.value = '';
  selected.value = (props.session.shared_with || []).map((u) => u.id);
  loading.value = true;
  try {
    candidates.value = await terminalApi.shareCandidates();
  } catch {
    candidates.value = [];
    message.error('用户列表加载失败');
  } finally {
    loading.value = false;
  }
});

async function submit() {
  if (!props.session) return;
  saving.value = true;
  try {
    const updated = await store.shareSession(props.session.id, selected.value);
    message.success(selected.value.length ? '分享已更新' : '已取消全部分享');
    emit('update:show', false);
    emit('saved', updated);
  } catch (e) {
    if (e && !e.__notified) message.error(e?.message || '分享失败');
  } finally {
    saving.value = false;
  }
}
</script>

<!-- 非 scoped：n-modal 传送到 body，卡片根节点不带本组件 data-v，
     用唯一类名 .term-share-modal 作全局约束（同 SessionModal 口径）。 -->
<style>
.term-share-modal {
  width: 420px;
  max-width: var(--overlay-max-width);
}
.term-share-modal .n-card-header {
  padding: 12px 16px 8px;
}
.term-share-modal .n-card-header__main {
  font-size: var(--fs-md);
}
.term-share-modal .n-card-content {
  padding: 10px 16px 6px;
}
.term-share-modal .n-card__footer {
  padding: 10px 16px;
}
.term-share-tip {
  display: flex;
  align-items: flex-start;
  gap: 6px;
  margin: 0 0 var(--sp-2);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
  line-height: 1.6;
}
.term-share-tip__icon {
  width: 13px;
  height: 13px;
  flex: 0 0 auto;
  margin-top: 2px;
  color: var(--brand-600);
}
.term-share-search {
  margin-bottom: var(--sp-2);
}
.term-share-search__icon {
  width: 14px;
  height: 14px;
  color: var(--text-tertiary);
}
.term-share-list {
  max-height: 320px;
  overflow-y: auto;
  display: flex;
  flex-direction: column;
  gap: 4px;
  padding-right: 2px;
  scrollbar-width: thin;
  scrollbar-color: var(--border-base) transparent;
}
.term-share-list::-webkit-scrollbar {
  width: 8px;
}
.term-share-list::-webkit-scrollbar-thumb {
  background: var(--border-base);
  border-radius: 4px;
}
.term-share-list::-webkit-scrollbar-thumb:hover {
  background: var(--text-tertiary);
}
.term-share-row {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
  padding: 6px 8px;
  border: 1px solid transparent;
  border-radius: var(--radius-md);
  cursor: pointer;
  transition: background var(--dur-fast) var(--ease-out), border-color var(--dur-fast) var(--ease-out);
}
.term-share-row:hover {
  background: var(--bg-hover);
}
.term-share-row.is-checked {
  background: var(--bg-selected);
  border-color: var(--brand-600);
}
.term-share-row__check {
  flex: 0 0 auto;
}
.term-share-row__avatar {
  display: inline-flex;
  align-items: center;
  justify-content: center;
  flex: 0 0 auto;
  width: 28px;
  height: 28px;
  border-radius: 50%;
  background: var(--brand-600);
  color: var(--on-brand);
  font-size: var(--fs-xs);
  font-weight: 600;
}
.term-share-row__meta {
  flex: 1;
  min-width: 0;
  display: flex;
  flex-direction: column;
}
.term-share-row__name {
  font-size: var(--fs-sm);
  font-weight: 500;
  color: var(--text-primary);
  overflow: hidden;
  text-overflow: ellipsis;
  white-space: nowrap;
}
.term-share-row__code {
  font-family: var(--font-mono);
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.term-share-row__tag {
  flex: 0 0 auto;
}
.term-share-empty {
  padding: var(--sp-5) var(--sp-3);
  text-align: center;
  font-size: var(--fs-sm);
  color: var(--text-tertiary);
}
.term-share-footer {
  display: flex;
  align-items: center;
  gap: var(--sp-2);
}
.term-share-footer__count {
  font-size: var(--fs-xs);
  color: var(--text-tertiary);
}
.term-share-footer__grow {
  flex: 1;
}
</style>