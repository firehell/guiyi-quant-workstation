import { test, expect } from '@playwright/test'

test('keeps same-opportunity close and labels hidden until the paired locks', async ({page})=>{
  const id='a'.repeat(32), digest='f'.repeat(64)
  const who={trigger:{},close:{}}
  const bars=[{i:0,o:'100',h:'102',l:'98',c:'101',v:'90',oi:'110000'}]
  const p={case_id:'P01',route:'ANCHOR',direction:'LONG',daily:bars,bars,minute_bars:bars,current:'101',tick:'1',observations:[],
    risk_distance:{LONG:'5',SHORT:'5'},reward_distance:{LONG:'10',SHORT:'10'}}
  await page.route('**/api/v1/backtests/luyao-pair/**',async route=>{
    const req=route.request()
    if(req.method()==='POST'){
      const [stage,r]=new URL(req.url()).pathname.split('/').slice(-2)
      expect(req.postDataJSON().prefix_digest).toBe(digest)
      expect(req.postDataJSON().labels).toHaveLength(1)
      who[stage][r]='2025-01-02T12:00:00+08:00'
    }
    const close=Object.keys(who.trigger).length===2
    return route.fulfill({json:{study_id:id,status:close?'CLOSE':'TRIGGER',case_count:1,locks:who,prefix_digest:digest,
      packets:[{...p,current:close?'112':'101'}],labels:null,cases:null,result:null}})
  })
  await page.goto('/backtests?view=luyao-pair&study='+id)
  const panel=page.getByRole('region',{name:'路遥双时点盲评'})
  await expect(panel.getByText(/当前价 101/)).toBeVisible()
  for(const r of ['A','B']){
    await expect(panel.getByText(/当前价 112/)).toHaveCount(0)
    await expect(panel.getByText('触发至收盘的判断变化')).toHaveCount(0)
    await panel.getByLabel('独立评者').selectOption(r)
    await panel.getByLabel('判断方向').selectOption('LONG')
    await panel.getByLabel('做不做').selectOption('no')
    await panel.getByLabel('结构有效',{exact:true}).selectOption('yes')
    await panel.getByLabel('触发有效',{exact:true}).selectOption('yes')
    await panel.getByLabel('判断依据').fill('对侧空间不足')
    await panel.getByRole('button',{name:'锁定 '+r+' 全部判断（1/1）'}).click()
    await expect(panel.getByLabel('独立评者')).toHaveValue('')
  }
  await expect(panel.getByText(/当前价 112/)).toBeVisible()
  await expect(panel.getByRole('region',{name:'逐例条件变化'})).toHaveCount(0)
})
