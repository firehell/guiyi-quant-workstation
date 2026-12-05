import assert from 'node:assert/strict'
import test from 'node:test'
import { createRenderer, h, nextTick, ref } from 'vue'
import { compileCurveComponent } from './helpers/compileCurveComponent.ts'

interface TestNode { type: string; props: Record<string, unknown>; parent: TestNode | null; children: TestNode[]; text: string; style: Record<string,unknown> }
function element(type: string): TestNode { return { type, props: {}, parent: null, children: [], text: '', style:{} } }
function findNode(node: TestNode, match: (candidate: TestNode) => boolean): TestNode | undefined {
  if (match(node)) return node
  for (const child of node.children) { const found = findNode(child, match); if (found) return found }
  return undefined
}
function findNodes(node: TestNode, match: (candidate: TestNode) => boolean): TestNode[] {
  return [match(node) ? node : null, ...node.children.flatMap((child) => findNodes(child, match))].filter((item): item is TestNode => item !== null)
}
function nodeText(node: TestNode): string { return [node.text, ...node.children.map(nodeText)].join(' ') }
function nodeOperations() {
  return {
    patchProp(node: TestNode, key: string, _previous: unknown, next: unknown) { node.props[key] = next },
    insert(child: TestNode, parent: TestNode, anchor: TestNode | null = null) { if (child.parent) child.parent.children = child.parent.children.filter(node => node !== child); child.parent = parent; const index = anchor === null ? -1 : parent.children.indexOf(anchor); if (index < 0) parent.children.push(child); else parent.children.splice(index, 0, child) },
    remove(child: TestNode) { if (child.parent === null) return; child.parent.children = child.parent.children.filter((item) => item !== child); child.parent = null },
    createElement: (type: string) => element(type), createText(text: string) { const node = element('#text'); node.text = text; return node }, createComment(text: string) { const node = element('#comment'); node.text = text; return node },
    setText(node: TestNode, text: string) { node.text = text }, setElementText(node: TestNode, text: string) { node.text = text; node.children = [] },
    parentNode(node: TestNode) { return node.parent }, nextSibling(node: TestNode) { if (node.parent === null) return null; const index = node.parent.children.indexOf(node); return node.parent.children[index + 1] ?? null }, querySelector() { return null }, setScopeId() {}, insertStaticContent(content: string, parent: TestNode, anchor: TestNode | null) { const node = element('#static'); node.text = content; node.parent = parent; const index = anchor ? parent.children.indexOf(anchor) : -1; if (index < 0) parent.children.push(node); else parent.children.splice(index, 0, node); return [node, node] as const },
  }
}

test('switching to the indicator chart preserves the physical contract and ordinary one-minute candles', async () => {
  const Nav = (await import(await compileCurveComponent(new URL('../src/components/market/detail/MarketDetailViewNav.vue', import.meta.url)))).default
  const identity = ref({ view: 'free', symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '1m' })
  const root = element('root')
  const app = createRenderer(nodeOperations()).createApp({ render: () => h(Nav, {
    identity: identity.value, singleChart: true, onSelect: (value: typeof identity.value) => { identity.value = value },
  }) })
  app.mount(root)
  assert.deepEqual(findNodes(root, n => n.props.role === 'tab').map(nodeText), ['自由看盘', '牛哇指标'])
  for (const [view, label] of [['newow', '牛哇指标'], ['free', '自由看盘']]) {
    const button = findNode(root, n => n.type === 'button' && nodeText(n) === label)!
    ;(button.props.onClick as () => void)()
    await nextTick()
    assert.deepEqual(identity.value, { view, symbol: 'jm', seriesKind: 'contract', contract: 'JM2601', frequency: '1m' })
    assert.equal(button.props['aria-selected'], true)
  }
  assert.equal(findNode(root, n => n.props['aria-label'] === '周期'), undefined)
  app.unmount()
})
