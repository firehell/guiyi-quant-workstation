import assert from 'node:assert/strict'
import test from 'node:test'
import { visualDonchian, visibleBuildStop, readVisualOverlayPreferences, readChartAnnotationPreferences, saveVisualOverlayPreferences } from '../src/utils/newowVisualOverlays.ts'
test('display channel is independently configurable and never spans an owner segment',()=>{
 const bars=Array.from({length:25},(_,i)=>({time:String(i),high:i+10,low:i,owner:i<22?'old':'new'}))
 const twenty=visualDonchian(bars,20),five=visualDonchian(bars,5)
 assert.equal(twenty[18]!.upper,null);assert.deepEqual(twenty[19],{time:'19',upper:29,lower:0})
 assert.equal(five[19]!.lower,15);assert.equal(twenty[22]!.upper,null)
 assert.deepEqual(visualDonchian(bars,4),[]);assert.deepEqual(visualDonchian(bars,121),[])
 assert.equal(bars[0]!.high,10)
})
test('stop anchors are visible owner BUILD references, CLEAR never becomes an entry, invalid values clear',()=>{
 const visible=[{time:'2026-01-01',owner:'a'},{time:'2026-01-02',owner:'a'}]
 const anchors=[{...visible[0]!,price:'100',action:'BUILD'},{...visible[1]!,price:'180',action:'CLEAR'}]
 assert.equal(visibleBuildStop(anchors,visible,0.07),93);assert.equal(visibleBuildStop(anchors,visible,0.12),88)
 assert.equal(visibleBuildStop(anchors,visible.slice(1),0.07),null)
 assert.equal(visibleBuildStop(anchors,[{time:'2026-01-03',owner:'b'}],0.07),null)
 assert.equal(visibleBuildStop([{...anchors[0]!,price:'NaN'}],visible,0.07),null)
})
test('overlay preferences default off and persist independently from business inputs',()=>{
 const original=Object.getOwnPropertyDescriptor(globalThis,'localStorage');const store=new Map<string,string>()
 Object.defineProperty(globalThis,'localStorage',{configurable:true,value:{getItem:(key:string)=>store.get(key)??null,setItem:(key:string,value:string)=>store.set(key,value)}})
 try{assert.deepEqual(readVisualOverlayPreferences(),{donchian:false,window:20,stop:false});saveVisualOverlayPreferences({donchian:true,window:120,stop:true});assert.deepEqual(readVisualOverlayPreferences(),{donchian:true,window:120,stop:true});store.set([...store.keys()][0]!,'{"window":121}');assert.equal(readVisualOverlayPreferences().window,20)}finally{if(original)Object.defineProperty(globalThis,'localStorage',original);else Reflect.deleteProperty(globalThis,'localStorage')}
})

test('observed stop survives scrolling but cannot cross identity, owner or removed BUILD', async () => {
 const { retainBuildStop, retainedStopPrice } = await import('../src/utils/newowVisualOverlays.ts')
 const anchors = [{ time:'2026-01-01', owner:'contract:segment:calc', price:'100', action:'BUILD' }]
 const observed = retainBuildStop(null, 'rb:day:dual', anchors, [{ time:'2026-01-01', owner:'contract:segment:calc' }])
 const offscreen = [{ time:'2026-01-02', owner:'contract:segment:calc' }]
 assert.equal(retainedStopPrice(retainBuildStop(observed,'rb:day:dual',anchors,offscreen),0.07),93)
 assert.equal(retainedStopPrice(observed,0.12),88)
 assert.equal(retainBuildStop(observed,'rb:week:dual',anchors,offscreen),null)
 assert.equal(retainBuildStop(observed,'rb:day:dual',anchors,[{time:'2026-01-02',owner:'contract:segment:new-calc'}]),null)
 assert.equal(retainBuildStop(observed,'rb:day:dual',[],offscreen),null)
 assert.equal(retainBuildStop(null,'rb:day:dual',anchors,offscreen),null)
 assert.equal(retainBuildStop(observed,'rb:day:dual',[{...anchors[0],price:'NaN'}],[{time:'2026-01-01',owner:'contract:segment:calc'}]),null)
})

test('global annotation preferences preserve old overlay keys in both writer directions', () => {
  const original = Object.getOwnPropertyDescriptor(globalThis, 'localStorage')
  let record = '{"window":25,"donchian":true,"stop":true}'
  Object.defineProperty(globalThis, 'localStorage', { configurable: true, value: {
    getItem: () => record,
    setItem: (_: string, value: string) => { record = value },
  } })
  try {
    assert.deepEqual(readChartAnnotationPreferences(), { pure: false, extrema: true, nineTurn: false, macdStructure: true, starMarks: true })
    saveVisualOverlayPreferences({ pure: true, extrema: false, nineTurn: true, macdStructure: false, starMarks: true })
    assert.deepEqual(readVisualOverlayPreferences(), { donchian: true, window: 25, stop: true })
    saveVisualOverlayPreferences({ donchian: false, window: 20, stop: false })
    assert.deepEqual(readChartAnnotationPreferences(), { pure: true, extrema: false, nineTurn: true, macdStructure: false, starMarks: true })
  } finally {
    if (original) Object.defineProperty(globalThis, 'localStorage', original)
    else Reflect.deleteProperty(globalThis, 'localStorage')
  }
})
