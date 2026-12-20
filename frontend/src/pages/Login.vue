<template>
  <div class="login-page">
    <!-- 背景层 -->
    <div class="login-bg"></div>

    <div class="login-scene">
      <!-- 登录卡片 -->
      <Transition name="login-card-enter">
        <div class="login-card" :class="{ 'login-card--stretch': loading }" v-show="visible">
          <header class="login-intro">
            <h1 class="login-title">您好，欢迎登录</h1>
            <p class="login-subtitle">Web 测试桩管理系统</p>
          </header>
          <form ref="formRef" :class="{ 'form-shake': shaking }" @submit.prevent="handleLogin">
            <label for="login-username" class="sr-only">登录账号</label>
            <div class="login-field-1">
              <n-form-item :show-feedback="false" style="margin-bottom: 16px">
                <n-input
                  v-model:value="formData.username"
                  placeholder="登录账号"
                  size="large"
                  class="login-input"
                  :status="usernameInvalid ? 'error' : undefined"
                  :input-props="{
                    id: 'login-username',
                    autocomplete: 'username',
                    'aria-label': '登录账号',
                  }"
                >
                  <template #prefix>
                    <UserOutlined class="input-prefix-icon" />
                  </template>
                </n-input>
              </n-form-item>
            </div>
            <label for="login-password" class="sr-only">登录密码</label>
            <div class="login-field-2">
              <n-form-item :show-feedback="false" style="margin-bottom: 0">
                <n-input
                  v-model:value="formData.password"
                  type="password"
                  placeholder="登录密码"
                  size="large"
                  class="login-input"
                  :status="passwordInvalid ? 'error' : undefined"
                  :input-props="{
                    id: 'login-password',
                    autocomplete: 'current-password',
                    'aria-label': '登录密码',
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
                登录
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
import { ref, reactive, onMounted, nextTick } from 'vue';
import { useRouter } from 'vue-router';
import { UserOutlined, LockOutlined } from '@vicons/antd';
import { useAuthStore } from '@/store/auth';

const router = useRouter();
const authStore = useAuthStore();

const visible = ref(false);
const loading = ref(false);
const errorMessage = ref('');
const usernameInvalid = ref(false);
const passwordInvalid = ref(false);
const errorRef = ref(null);
const formRef = ref(null);
const shaking = ref(false);

const formData = reactive({ username: '', password: '' });

onMounted(() => {
  visible.value = true;
});

async function handleLogin() {
  if (loading.value) return;
  errorMessage.value = '';
  usernameInvalid.value = !formData.username.trim();
  passwordInvalid.value = !formData.password.trim();
  if (usernameInvalid.value || passwordInvalid.value) {
    triggerShake();
    return;
  }
  loading.value = true;
  try {
    await authStore.login(formData.username, formData.password);
    formData.password = '';
    // 登录后立即拉取用户信息：右上角头像/名称与权限菜单（用户管理入口）依赖它；
    // 失败不阻断跳转（守卫里还会兑底再拉一次）
    await authStore.fetchMe().catch(() => {});
    // 强制改密（S9）：默认口令账号先去改密页
    if (authStore.user?.must_change_password) {
      router.push('/change-password');
    } else {
      router.push('/rules');
    }
  } catch (e) {
    errorMessage.value = e.message || '用户名或密码错误';
    formData.password = '';
    triggerShake();
    await nextTick();
    if (errorRef.value) errorRef.value.focus?.();
  } finally {
    loading.value = false;
  }
}

// 校验失败时抖动表单，提供即时的非颜色反馈（设计文档 7.2.8）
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

.sr-only {
  position: absolute;
  width: 1px;
  height: 1px;
  padding: 0;
  margin: -1px;
  overflow: hidden;
  clip: rect(0, 0, 0, 0);
  border: 0;
}
</style>
