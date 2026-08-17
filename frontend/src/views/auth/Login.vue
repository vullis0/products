<script setup>
import { ref, reactive } from 'vue'
import { useRouter, useRoute } from 'vue-router'
import { ElMessage } from 'element-plus'
import { User, Lock } from '@element-plus/icons-vue'
import { useAuthStore } from '../../stores/auth.js'
import { BRAND } from '../../config/brand.js'
import { firstAllowedPath } from '../../router/menu.js'

const router = useRouter()
const route = useRoute()
const auth = useAuthStore()

const form = reactive({ username: '', password: '' })
const loading = ref(false)
const errMsg = ref('')

async function onSubmit() {
  errMsg.value = ''
  if (!form.username || !form.password) {
    errMsg.value = '请输入用户名和密码'
    return
  }
  loading.value = true
  try {
    const u = await auth.login(form.username.trim(), form.password)
    ElMessage.success(`欢迎，${u.name}`)
    // 落地页：优先 redirect 回原页，否则跳该账号首个有权菜单（避免落到无权页发接口 403）
    const to = route.query.redirect || firstAllowedPath(auth.can) || '/list'
    router.replace(to)
  } catch (e) {
    errMsg.value = e.message || '登录失败'
  } finally {
    loading.value = false
  }
}
</script>

<template>
  <div class="login-wrap">
    <!-- 左：政务品牌区（与登录后侧栏同一 BRAND 事实源，保持业务一致） -->
    <div class="brand-side">
      <div class="brand-inner">
        <div class="emblem">{{ BRAND.logoChar }}</div>
        <div class="sys-name">{{ BRAND.fullName }}</div>
        <div class="sys-sub">{{ BRAND.subtitle }}</div>
        <div class="gov-name">{{ BRAND.govName }}</div>
        <div class="brand-note">{{ BRAND.note }}</div>
      </div>
      <div class="brand-foot">{{ BRAND.copyright }}</div>
    </div>

    <!-- 右：登录表单 -->
    <div class="form-side">
      <div class="form-card">
        <h2 class="form-title">账号登录</h2>
        <p class="form-sub">请使用政务账号登录办件系统</p>

        <el-alert v-if="errMsg" :title="errMsg" type="error" :closable="false" show-icon class="err" />

        <el-form label-position="top" @submit.prevent="onSubmit">
          <el-form-item label="用户名">
            <el-input
              v-model="form.username"
              size="large"
              placeholder="请输入用户名"
              :prefix-icon="User"
              clearable
              @keyup.enter="onSubmit"
            />
          </el-form-item>
          <el-form-item label="密码">
            <el-input
              v-model="form.password"
              type="password"
              size="large"
              placeholder="请输入密码"
              :prefix-icon="Lock"
              show-password
              @keyup.enter="onSubmit"
            />
          </el-form-item>
          <el-button
            type="primary"
            size="large"
            class="submit-btn"
            :loading="loading"
            @click="onSubmit"
          >登 录</el-button>
        </el-form>

        <div class="form-foot">
          忘记密码请联系系统管理员
        </div>
      </div>
    </div>
  </div>
</template>

<style scoped>
.login-wrap { display: flex; min-height: 100vh; background: var(--bg); }

/* 左品牌区（政务深蓝，克制） */
.brand-side {
  flex: 0 0 46%;
  background: #0E1B33;
  color: #C3CCDA;
  display: flex;
  flex-direction: column;
  justify-content: center;
  padding: 48px 56px;
  position: relative;
  overflow: hidden;
}
.brand-side::after {
  content: '';
  position: absolute; right: -80px; bottom: -80px;
  width: 320px; height: 320px; border-radius: 50%;
  border: 1px solid rgba(255,255,255,.05);
  box-shadow: 0 0 0 40px rgba(255,255,255,.02);
}
.brand-inner { position: relative; z-index: 1; }
.emblem {
  width: 64px; height: 64px; border-radius: 12px;
  background: var(--primary); color: #fff;
  font-size: 34px; font-weight: 700;
  display: flex; align-items: center; justify-content: center;
  margin-bottom: 28px;
}
.sys-name { font-size: 30px; font-weight: 700; color: #fff; letter-spacing: 1px; }
.sys-sub { font-size: 15px; margin-top: 8px; color: #A9B6CE; letter-spacing: 2px; }
.gov-name { font-size: 17px; margin-top: 10px; color: #8FA0BC; }
.brand-note { margin-top: 22px; font-size: 13.5px; color: #6B7A96; line-height: 1.9; }
.brand-foot { position: relative; z-index: 1; margin-top: auto; font-size: 12px; color: #4C5A74; }

/* 右表单区 */
.form-side { flex: 1; display: flex; align-items: center; justify-content: center; padding: 24px; }
.form-card { width: 100%; max-width: 380px; }
.form-title { font-size: 24px; font-weight: 700; color: var(--text); }
.form-sub { font-size: 13px; color: var(--text-3); margin: 8px 0 24px; }
.err { margin-bottom: 16px; }
.submit-btn { width: 100%; margin-top: 8px; letter-spacing: 4px; }
.form-foot { margin-top: 22px; font-size: 12px; color: var(--text-3); text-align: center; line-height: 1.8; }

/* 窄屏堆叠：隐藏品牌区 */
@media (max-width: 760px) {
  .brand-side { display: none; }
}
</style>
