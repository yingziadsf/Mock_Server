import { defineStore } from 'pinia';
import { authApi } from '@/api';
import { clearSession, getToken, installToken } from '@/utils/session';

export const useAuthStore = defineStore('auth', {
  state: () => ({
    token: getToken(),
    user: null,
  }),
  actions: {
    async login(username, password) {
      const data = await authApi.login({ username, password });
      this.token = data.access_token;
      // force：新登录无条件覆盖，开启全新会话（sat 从此刻起算）
      installToken(data.access_token, data.idle_timeout, true);
      return data;
    },
    async fetchMe() {
      this.user = await authApi.me();
      return this.user;
    },
    logout() {
      this.token = '';
      this.user = null;
      clearSession();
    },
  },
});
