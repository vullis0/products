<script setup>
// 全局 Element Plus 中文语言包：el-table 空态「No Data」→「暂无数据」等默认英文文案统一中文化
import { ElConfigProvider } from 'element-plus'
import zhCn from 'element-plus/es/locale/lang/zh-cn'
</script>

<template>
  <el-config-provider :locale="zhCn">
    <router-view />
  </el-config-provider>
</template>
