<script setup lang="ts">
import { ref } from 'vue'

const confirmation = ref<HTMLDialogElement>()
const stages = [
  ['券商只读接入', '核对 CTP 账户身份、交易日和结算状态，读取资金、持仓、委托与成交。'],
  ['订单草稿', '填写物理合约、方向、开平、价格和手数，记录所选账户与行情时点。'],
  ['资金与风控检查', '核对交易时段、可用资金、保证金、可平仓、价格步长与手数限制。'],
  ['人工确认', '核对最终参数与风控结果。账户、报价或条件变化后重新检查。'],
  ['柜台对账与审计', '保留委托、部分成交、撤单、拒单、结算和人工操作记录。'],
]
</script>

<template>
  <p class="sim-warning" role="status">实盘尚未开放。以下是接入流程和订单确认界面的设计预览。</p>
  <div class="sim-columns">
    <section class="sim-panel">
      <h2>实盘接入与执行流程</h2>
      <ol class="live-stages">
        <li v-for="[title, text] in stages" :key="title"><strong>{{ title }}</strong><p>{{ text }}</p></li>
      </ol>
    </section>
    <section class="sim-panel">
      <h2>订单草稿预览</h2>
      <dl class="sim-kv">
        <dt>账户</dt><dd>期货公司 CTP · 待接入</dd>
        <dt>物理合约</dt><dd>JM2701 · 示例</dd>
        <dt>方向与开平</dt><dd>买入开仓 · 示例</dd>
        <dt>价格与手数</dt><dd>限价 1,512.0 · 1 手 · 示例</dd>
        <dt>资金与风险</dt><dd>待核验</dd>
      </dl>
      <button type="button" @click="confirmation?.showModal()">查看确认单样式</button>
    </section>
  </div>
  <dialog ref="confirmation" class="sim-dialog" aria-labelledby="simulation-draft-confirm-title">
    <div class="sim-panel-head">
      <h2 id="simulation-draft-confirm-title">人工确认单 · 样式预览</h2>
      <button type="button" autofocus @click="confirmation?.close()">关闭</button>
    </div>
    <p>实盘尚未开放。</p>
    <dl class="sim-kv">
      <dt>草稿参数</dt><dd>JM2701 · 买入开仓 · 限价 1,512.0 · 1 手</dd>
      <dt>检查结果</dt><dd>账户、行情、可用资金及风险待核验</dd>
      <dt>确认记录</dt><dd>操作员、确认时点、草稿版本与核验版本</dd>
    </dl>
  </dialog>
</template>

<style scoped>
.live-stages { display: grid; gap: 12px; margin: 12px 0 0; padding-left: 22px; }
.live-stages li + li { border-top: 1px solid var(--gy-border); padding-top: 9px; }
.live-stages p { margin: 3px 0 0; }
</style>
