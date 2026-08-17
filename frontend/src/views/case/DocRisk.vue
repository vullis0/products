<template>
  <main class="planned-page" aria-labelledby="planned-title">
    <div class="planned-state">
      <el-icon class="planned-icon" aria-hidden="true"><Setting /></el-icon>
      <h1 id="planned-title">该功能正在规划中</h1>
      <p>文书风险识别（答复文书要素合规体检）为二期功能，一期暂未开放。</p>
    </div>
  </main>
</template>

<style scoped>
.planned-page {
  display: grid;
  min-height: calc(100vh - 104px);
  min-height: calc(100dvh - 104px);
  box-sizing: border-box;
  place-items: center;
  padding: 0 16px 18vh;
  text-align: center;
}

.planned-state {
  max-width: 680px;
}

.planned-icon {
  color: #C7D2E1;
  font-size: 52px;
}

.planned-state h1 {
  margin: 24px 0 14px;
  color: #556170;
  font-size: 18px;
  font-weight: 600;
  line-height: 1.4;
}

.planned-state p {
  margin: 0;
  color: #A5AFBD;
  font-size: 14px;
  line-height: 1.7;
}

@media (max-width: 720px) {
  .planned-page {
    min-height: calc(100vh - 138px);
    min-height: calc(100dvh - 138px);
    padding-bottom: 10vh;
  }

  .planned-icon {
    font-size: 48px;
  }

  .planned-state h1 {
    margin-top: 20px;
  }
}
</style>
