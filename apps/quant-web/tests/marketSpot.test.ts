import test from 'node:test'
import assert from 'node:assert/strict'
import { spotReference } from '../src/utils/marketSpot.ts'

const day = '2026-12-21'
const eg = { symbol: 'eg', price: 4954, quoteDay: day, contract: 'EG2702' }
const quote = { price: '5791.67', date: day, unit: '元/吨', instrument: '乙二醇' }
test('same-day spot minus futures uses spot as denominator', () => {
  const result = spotReference(eg, { sunsirs: { eg: quote } }, day)
  assert.equal(result.basis, 837.67)
  assert.ok(Math.abs(result.basisRate! - 837.67 / 5791.67) < 1e-12)
  assert.equal(spotReference({ ...eg, price: 6000 }, { sunsirs: { eg: quote } }, day).basis, -208.33)
})
test('never mix benchmark sources, mismatched units, dates or missing owners', () => {
  assert.equal(spotReference(eg, { rqdata: { eg: quote } }, day).spot, null)
  assert.equal(spotReference({ ...eg, symbol: 'ic' }, { sunsirs: { ic: quote } }, day).spot, null)
  for (const price of ['0', 'NaN', '-1', 'Infinity']) {
    assert.equal(spotReference(eg, { sunsirs: { eg: { ...quote, price } } }, day).spot, null)
  }
  assert.equal(spotReference(eg, { sunsirs: { eg: { ...quote, unit: '元/克' } } }, day).spot, null)
  assert.equal(spotReference(eg, { sunsirs: { eg: quote } }, '2026-12-22').basis, null)
  assert.equal(spotReference({ ...eg, contract: null }, { sunsirs: { eg: quote } }, day).basis, null)
  const iron = spotReference({ ...eg, symbol: 'i' }, { sunsirs: { i: { ...quote, instrument: '铁矿石', unit: '元/湿吨' } } }, day)
  assert.equal(iron.spot, 5791.67)
  assert.equal(iron.basisRate, null)
})
test('normalize egg and hog price units before comparison', () => {
  const tables = { sunsirs: { jd: { ...quote, price: '8.20', instrument: '鸡蛋', unit: '元/公斤' }, lh: { ...quote, price: '9.78', instrument: '生猪', unit: '元/公斤' } } }
  assert.equal(spotReference({ ...eg, symbol: 'jd', contract: 'JD2702' }, tables, day).spot, 4100)
  assert.equal(spotReference({ ...eg, symbol: 'lh', contract: 'LH2703' }, tables, day).spot, 9780)
})

test('reject legacy gold response and wrong instrument on the ricequant channel', () => {
  const au = { ...eg, symbol: 'au', contract: 'AU2702', price: 790 }
  const gold = { ...quote, instrument: '黄金', price: '789.33', unit: '元/克' }
  assert.equal(spotReference(au, { rqdata: { au: gold } }, day).spot, null)
  const tagged = { ...gold, source: 'rqdata', code: 'AU9999.SGEX' }
  assert.equal(spotReference(au, { rqdata: { au: tagged } }, day).basis, -0.67)
  assert.equal(spotReference(au, { rqdata: { au: { ...tagged, code: 'AG9999.SGEX' } } }, day).basis, null)
})

test('supplements preserve dates and units and never treat ungraded fruit or Oman as delivery prices', () => {
  const sc = { ...quote, source: 'supplement', code: 'sc', instrument: '阿曼原油', price: '79.51', unit: '美元/桶', date: '2026-12-11' }
  const oil = spotReference({ ...eg, symbol: 'sc', contract: 'SC2702' }, { supplement: { sc } }, day)
  assert.equal(oil.spotUnit, '美元/桶')
  assert.equal(oil.spotDay, '2026-12-11')
  assert.equal(oil.basis, null)
  const ap = { ...sc, date: day, code: 'ap', instrument: '苹果', price: '7', unit: '元/公斤' }
  const apple = spotReference({ ...eg, symbol: 'ap', contract: 'AP2703' }, { supplement: { ap } }, day)
  assert.equal(apple.spot, 7000)
  assert.equal(apple.basis, null)
  const ec = { ...sc, date: day, code: 'ec', instrument: 'SCFIS 欧洲航线', price: '2900.68', unit: '点' }
  const contract = { ...eg, symbol: 'ec', price: 3806.50, contract: 'EC2701' }
  assert.equal(spotReference(contract, { supplement: { ec } }, day).basis, -905.82)
  assert.equal(spotReference(contract, { supplement: { ec } }, '2026-12-22').basis, null)
  assert.equal(spotReference(contract, { supplement: { ec: sc } }, day).spot, null)
})
