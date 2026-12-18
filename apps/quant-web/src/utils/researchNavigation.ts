export type ResearchKind = 'backtest' | 'case' | 'fills' | 'panel' | 'factor' | 'correlation' | 'event' | 'event_test' | 'search' | 'assistant'

interface ResearchView {
  id: string
  label: string
  kind?: ResearchKind
}

interface ResearchSection {
  label: string
  views: readonly ResearchView[]
}

export const researchSections: readonly ResearchSection[] = [
  { label: '研究总览', views: [{ id: 'workspace', label: '工作台' }, { id: 'history', label: '研究历史' }] },
  { label: '统计分析', views: [
    { id: 'backtest', label: '回测统计', kind: 'backtest' },
    { id: 'product-matrix', label: '多品种研究' },
    { id: 'htdy-portfolios', label: '火天大有组合' },
    { id: 'paired', label: '策略配对比较' },
    { id: 'cases', label: '交易案例统计', kind: 'case' },
    { id: 'accounts', label: '账户与参考证据', kind: 'fills' },
  ] },
  { label: '因子研究', views: [
    { id: 'panel', label: '同步横截面', kind: 'panel' },
    { id: 'factor-catalog', label: '因子目录' },
    { id: 'factor-detail', label: '因子详情' },
    { id: 'factor', label: '因子实验', kind: 'factor' },
    { id: 'factor-correlations', label: '因子相关性', kind: 'correlation' },
  ] },
  { label: '事件研究', views: [
    { id: 'event', label: '事件研究', kind: 'event' },
    { id: 'event-test', label: '事件稳健检验', kind: 'event_test' },
  ] },
  { label: '策略研究', views: [
    { id: 'attribution', label: '策略归因', kind: 'backtest' },
    { id: 'environment', label: '市场环境', kind: 'backtest' },
    { id: 'oos', label: 'OOS 研究方案', kind: 'search' },
  ] },
  { label: 'AI 研究', views: [
    { id: 'assistant', label: '研究助手', kind: 'assistant' },
    { id: 'report', label: '研究报告', kind: 'assistant' },
  ] },
]

export const researchKindLabels: Record<ResearchKind, string> = {
  backtest: '回测统计', case: '交易案例', fills: '账户与参考证据', panel: '同步横截面', factor: '因子实验',
  correlation: '因子相关性', event: '事件研究', event_test: '事件稳健检验', search: 'OOS 研究方案', assistant: 'AI 研究',
}

const viewsByKind: Record<ResearchKind, string> = {
  backtest: 'backtest', case: 'cases', fills: 'accounts', panel: 'panel', factor: 'factor', event: 'event',
  correlation: 'factor-correlations', event_test: 'event-test', search: 'oos', assistant: 'assistant',
}

export function resolveResearchView(view: unknown, legacyMode?: unknown, taskKind?: unknown, legacyRoute = false) {
  const explicit = researchSections.flatMap(section => section.views).find(item => item.id === view)
  if (explicit) return explicit
  const kind = typeof legacyMode === 'string' && Object.hasOwn(viewsByKind, legacyMode) ? legacyMode
    : typeof taskKind === 'string' && Object.hasOwn(viewsByKind, taskKind) ? taskKind : undefined
  const id = kind === 'assistant' && !legacyMode ? 'report' : kind ? viewsByKind[kind as ResearchKind]
    : legacyRoute ? 'backtest' : 'workspace'
  return researchSections.flatMap(section => section.views).find(item => item.id === id)!
}

export function researchStatus(status: string) {
  return ({ SUCCEEDED: '结果可查', RUNNING: '计算中', CANCELING: '取消中', CANCELED: '已取消', FAILED: '失败',
    QUEUED: '排队中', TRAINING: '训练中', TESTING: '测试中', INSUFFICIENT: '证据不足', BLOCKED: '受阻',
    AVAILABLE: '可用', NOT_CONFIGURED: '未配置', EXACT_CASE_REQUIRED: '需指定案例',
    LOCAL_MODEL_NOT_CONFIGURED: '待配置本地模型', EXACT_PUBLISHED_RESEARCH_REQUIRED: '需选择已发布研究',
    EXACT_ACCOUNT_SCOPE_REQUIRED: '需指定来源范围', EXACT_MARKET_WINDOW_REQUIRED: '需指定行情窗口',
    VERIFIED_ACCOUNT_SETTLEMENT_REQUIRED: '待核验账户结算' } as Record<string, string>)[status] ?? status
}
