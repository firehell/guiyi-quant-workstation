import { test, expect } from '@playwright/test'

test('opens anchor-only design and renders both revealed pressure comparisons', async ({page}) => {
  await page.addInitScript(() => {
    window.chartLabels = []
    const draw = CanvasRenderingContext2D.prototype.fillText
    CanvasRenderingContext2D.prototype.fillText = function(text,...args) {
      if (this.canvas.closest('.backtest-chart')) window.chartLabels.push(text.trim())
      return draw.call(this,text,...args)
    }
  })
  const id = 'c'.repeat(32)
  const bars = [{i:0,o:'100',h:'102',l:'98',c:'101',v:'90',oi:'110000'}]
  const trigger = {case_id:'W01',route:'ANCHOR',direction:'LONG',current:'100',tick:'1',bars,daily:bars,
    minute_bars:bars,observations:[],flow_observations:[],risk_distance:{LONG:'5'},reward_distance:{LONG:'10'}}
  const close = {...trigger,current:'106'}
  const engine = {pressure:'111',distance:'11',passes_2r:true}
  const candidate = {pressure:'107.0',distance:'7',passes_2r:false}
  const actual = {pressure:'107',distance:'7',passes_2r:false,price_delta_ticks:'-4',take:false}
  const comp = {reference:'100',required_space:'10',tick:'1',engine,candidate,reviewers:{A:actual,B:actual}}
  const metrics = {checks:{}}
  const review = {transition:'skip_to_skip',trigger:metrics,close:metrics,frozen_levels_at_close:metrics,changes:[],
    trigger_reason:'局部结构',close_reason:'收盘局部结构'}
  const result = {routes:{},cases:[{...trigger,contract:'C2509',trigger_at:'2025-08-05T11:00:00+08:00',
    cutoff:'2025-08-05T15:00:00+08:00',reviews:{A:review,B:review},
    pressure_comparison:{trigger:comp,close:{...comp,reference:'106',candidate:{pressure:null,distance:null,passes_2r:null}}}}]}
  await page.route('**/api/v1/backtests/luyao-pair*', async route => {
    expect(route.request().method()).toBe('GET')
    return route.fulfill({json:{items:[{study_id:id,created_at:'2025-02-03T15:00:00+08:00',status:'REVEALED',case_count:1}],total:1}})
  })
  await page.route('**/api/v1/backtests/luyao-pair/'+id, route => route.fulfill({json:{
    study_id:id,status:'REVEALED',locks:{trigger:{},close:{}},case_count:1,
    cases:[{case_id:'W01',trigger,close}],result,labels:null}}))
  await page.goto('/backtests?view=luyao-pair')
  await expect(page.getByRole('button',{name:/创建|锁定/})).toHaveCount(0)
  await page.getByRole('link',{name:id}).click()
  const region = page.getByRole('region',{name:'压力位对照'})
  const chart = page.getByRole('img',{name:'当前时点匿名行情'})
  await expect(chart).toHaveAttribute('aria-description', 'A／B／近端候选 107，引擎 111')
  await expect.poll(() => page.evaluate(() => window.chartLabels.some(t=>t.includes('A／B／近端候选')))).toBe(true)
  await page.getByLabel('观察时点').selectOption('close')
  await expect(chart).toHaveAttribute('aria-description', 'A／B 107，引擎 111')
  const before = region.getByRole('table',{name:/触发当根/})
  await expect(before.getByRole('row',{name:/评者 A/})).toContainText('-4')
  await expect(before.getByRole('row',{name:/评者 A/})).toContainText('放弃')
  await expect(before.getByRole('row',{name:/引擎确认枢轴/})).toContainText('通过')
  await expect(region.getByRole('table',{name:/收盘重评.*106/})).toBeVisible()
})
