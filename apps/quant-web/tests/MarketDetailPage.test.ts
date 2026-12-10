import assert from 'node:assert/strict'
import { readFileSync } from 'node:fs'
import test from 'node:test'
import { parse } from '@vue/compiler-sfc'

const componentUrl = new URL('../src/pages/market/MarketDetailPage.vue', import.meta.url)
const mainLayoutUrl = new URL('../src/layouts/MainLayout.vue', import.meta.url)
function page() {
  const source = readFileSync(componentUrl, 'utf8')
  const parsed = parse(source, { filename: componentUrl.pathname })
  assert.deepEqual(parsed.errors, [])
  assert.ok(parsed.descriptor.scriptSetup)
  assert.ok(parsed.descriptor.template)
  return { source, template: parsed.descriptor.template.content }
}

test('mounts ordinary and Newow indicator charts in the shared workspace', () => {
  const { source, template } = page()
  assert.match(template, /<MarketKlineStage/)
  assert.match(template, /<FreeChartWorkspace/)
  assert.match(template, /:workstation-panes="supportedPanes \? workstationPanes : \[\]"/)
  assert.doesNotMatch(source, /NewowProductWorkspace|HtdyDetailWorkspace|NewowMarketReferencePanel/)
  assert.doesNotMatch(source, /useNewowHistoricalChart|useHistoricalStatus|referenceTrading/)
  assert.equal((template.match(/data-detail-section="workspace-slot"/g) ?? []).length, 1)
})

test('a retired trade receipt stays outside the live detail chart', () => {
  const { source, template } = page()
  assert.match(source, /retiredTradeArchiveIdentity\(route\.query\)/)
  const [invalid, valid] = template.split(`<template v-else-if="routeResult.kind === 'valid'">`)
  assert.ok(invalid && valid)
  assert.match(invalid, /routeResult\.code === 'PRODUCT_RETIRED'/)
  assert.match(invalid, /<ArchivedTradeLocation v-if="retiredTradeReceipt"[^>]+receipt-only/)
  assert.doesNotMatch(valid, /ArchivedTradeLocation/)
})

test('history selection uses the Canonical snapshot and can fall back to ordinary dated candles', () => {
  const { source, template } = page()
  assert.match(source, /indicators\.snapshot\.value\?\.bars \?\? fallbackBars\.value/)
  assert.match(source, /getMarketBarsPage\(JSON.parse\(query\)/)
  assert.match(source, /!candidatePreview\.enabled && !pinnedChart\.value/)
  assert.match(source, /newowSource === 'canonical-recompute'/)
  assert.match(source, /newowTradingDay/)
  assert.match(template, /盘后归档副图/)
})

test('canonicalizes omitted routes and keeps the shared detail canvas mounted', () => {
  const { source, template } = page()
  assert.match(source, /route\.query\.view === undefined/)
  assert.match(template, /data-testid="market-detail-migration-notice"/)
  assert.match(template, /<main class="market-detail-page workstation-market"/)
  assert.match(template, /<MarketDetailQuoteHeader[^>]+unified newow/)
  assert.match(template, /<MarketDetailViewNav[\s\S]+<section class="market-detail-page__workspace"/)
  assert.doesNotMatch(template, /routeResult\.identity\.view === 'trend'/)
})

test('gives every market detail route the same full-width layout canvas', () => {
  const source = readFileSync(mainLayoutUrl, 'utf8')
  assert.match(source, /class="ws-content"/)
  assert.match(source, /<RouterView v-else v-slot="\{ Component \}">/)
  assert.doesNotMatch(source, /content--newow-detail|route\.query\.view === 'newow'/)
})
