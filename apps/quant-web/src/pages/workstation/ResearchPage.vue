<template>
  <div class="research">
    <main>
      <h1>研究中心</h1>
      <nav aria-label="研究入口">
        <RouterLink to="/research/statistics?view=product-matrix"><strong>多品种研究</strong><small>43 品种成本对照、共享账户与模拟日结复盘</small></RouterLink>
        <RouterLink to="/backtests?view=archive"><strong>牛哇历史实验 P3/P4</strong><small>已归档 Run、逐笔和结算权益</small></RouterLink>
        <RouterLink to="/research/statistics?view=htdy-portfolios"><strong>火天大有组合</strong><small>六品种共享资金、组合风险与逐笔复盘</small></RouterLink>
        <RouterLink to="/research/statistics?mode=backtest"><strong>回测统计</strong><small>已发布 Run、净收益与逐笔回放</small></RouterLink>
        <RouterLink to="/research/statistics?mode=factor"><strong>因子与事件研究</strong><small>固定窗口、因子分组与事件样本</small></RouterLink>
        <RouterLink to="/research/statistics?mode=case"><strong>交易案例研究</strong><small>关联交易计划、操作与复盘证据</small></RouterLink>
        <RouterLink to="/research/subing-decision?mode=history"><strong>苏冰独立量化回放</strong><small>模型历史运行与物理合约记录</small></RouterLink>
      </nav>
    </main>
  </div>
</template>

<style scoped>
.research { min-height: 100%; background: var(--gy-bg-app); }
main { max-width: 1600px; margin: auto; padding: 24px 32px; }
h1 { margin: 0 0 14px; font-size: 24px; }
.research nav { display: grid; grid-template-columns: repeat(auto-fit,minmax(180px,1fr)); gap: 9px; }
.research nav a { display: grid; gap: 4px; padding: 12px; border-radius: 5px; border: 1px solid var(--gy-border); background: var(--gy-bg-panel); }
.research nav a:hover { background: var(--gy-bg-hover); }
.research nav small { color: var(--gy-text-secondary); }
</style>
