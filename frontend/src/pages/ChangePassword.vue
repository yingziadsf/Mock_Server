<template>
  <div class="login-page">
    <!-- 背景层 -->
    <div class="login-bg"></div>

    <div class="login-scene">
      <!-- 改密卡片：复用登录卡视觉（392px / 同一定位锚点） -->
      <Transition name="login-card-enter">
        <div class="login-card" v-show="visible">
          <header class="login-intro">
            <h1 class="login-title">修改密码</h1>
            <p class="login-subtitle">{{ subtitle }}</p>
          </header>
          <form :class="{ 'form-shake': shaking }" @submit.prevent="handleSubmit">
            <label for="cp-current" class="sr-only">当前密码</label>
            <div class="login-field-1">
              <n-form-item :show-feedback="false" style="margin-bottom: 16px">
                <n-input
                  v-model:value="formData.current"
                  type="password"
                  placeholder="当前密码"
                  size="large"
                  class="login-input"
                  :status="currentInvalid ? 'error' : undefined"
                  :input-props="{
                    id: 'cp-current',
                    autocomplete: 'current-password',
                    'aria-label': '当前密码',
                  }"
                >
                  <template #prefix>
                    <LockOutlined class="input-prefix-icon" />
                  </template>
                </n-input>
              </n-form-item>
            </div>
            <label for="cp-new" class="sr-only">新密码</label>
            <div class="login-field-2">
              <n-form-item :show-feedback="false" style="margin-bottom: 16px">
                <n-input
                  v-model:value="formData.new"
                  type="password"
                  placeholder="新密码（至少 6 位）"
                  size="large"
                  class="login-input"
                  :status="newInvalid ? 'error' : undefined"
                  :input-props="{
                    id: 'cp-new',
                    autocomplete: 'new-password',
                    'aria-label': '新密码',
                  }"
                >
                  <template #prefix>
                    <LockOutlined class="input-prefix-icon" />
                  </template>
                </n-input>
              </n-form-item>
            </div>
            <label for="cp-confirm" class="sr-only">确认新密码</label>
            <div class="login-field-2">
              <n-form-item :show-feedback="false" style="margin-bottom: 0">
                <n-input
                  v-model:value="formData.confirm"
                  type="password"
                  placeholder="确认新密码"
                  size="large"
                  class="login-input"
                  :status="confirmInvalid ? 'error' : undefined"
                  :input-props="{
                    id: 'cp-confirm',
                    autocomplete: 'new-password',
                    'aria-label': '确认新密码',
                  }"
                >
                  <template #prefix>
                    <LockOutlined class="input-prefix-icon" />
                  </template>
                </n-input>
              </n-form-item>
            </div>
            <div class="login-field-3">
              <n-button
                type="primary"
                size="large"
                block
                :loading="loading"
                attr-type="submit"
                class="login-submit"
              >
                确认修改
              </n-button>
              <div
                v-if="errorMessage"
                class="login-error"
                role="alert"
                tabindex="-1"
                ref="errorRef"
              >
                {{ errorMessage }}
              </div>
            </div>
          </form>
        </div>
      </Transition>
    </div>
  </div>
</template>

<script setup>
import { ref, reactive, computed, onMounted, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import { LockOutlined } from '@vicons/antd';
import { useAuthStore } from '@/store/auth';
import { authApi } from '@/api';

const router = useRouter();
const authStore = useAuthStore();

const visible = ref(false);
const loading = ref(false);
const errorMessage = ref('');
const currentInvalid = ref(false);
const newInvalid = ref(false);
const confirmInvalid = ref(false);
const errorRef = ref(null);
const shaking = ref(false);

const formData = reactive({ current: '', new: '', confirm: '' });

const subtitle = computed(() =>
  authStore.user?.must_change_password
    ? '检测到默认密码，请设置新密码后继续'
    : 'Web 测试桩管理系统'
);

onMounted(() => {
  visible.value = true;
});

async function handleSubmit() {
  if (loading.value) return;
  errorMessage.value = '';
  currentInvalid.value = !formData.current;
  newInvalid.value = formData.new.length < 6;
  confirmInvalid.value = formData.new !== formData.confirm;
  if (currentInvalid.value || newInvalid.value || confirmInvalid.value) {
    if (confirmInvalid.value && !newInvalid.value) {
      errorMessage.value = '两次输入的新密码不一致';
    } else if (newInvalid.value) {
      errorMessage.value = '新密码至少 6 位';
    }
    triggerShake();
    return;
  }
  loading.value = true;
  try {
    await authApi.changePassword({
      current_password: formData.current,
      new_password: formData.new,
    });
    if (authStore.user) authStore.user.must_change_password = false;
    formData.current = formData.new = formData.confirm = '';
    router.push('/rules');
  } catch (e) {
    errorMessage.value = e.message || '密码修改失败';
    triggerShake();
    await nextTick();
    errorRef.value?.focus?.();
  } finally {
    loading.value = false;
  }
}

function triggerShake() {
  shaking.value = false;
  nextTick(() => {
    shaking.value = true;
    setTimeout(() => { shaking.value = false; }, 400);
  });
}
</script>

<style scoped>
@import '@/styles/login-page.css';
</style>
