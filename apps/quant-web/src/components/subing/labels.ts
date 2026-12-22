const labels:Record<string,string>={BAR_CLOSE:'普通完成Bar',DAY_END:'日终记录',NEXT_OPEN_AFTER_DAY_END:'下一开盘检查',NEXT_SESSION_OPEN_REVIEW:'记录持仓，等待下一开盘复核',EXIT_EXECUTION:'既有退出义务继续，等待后续模型成交',INTENT_EXECUTION:'等待后续模型执行',BREAK_CONFIRMATION:'等待连续三根收盘确认',REQUIRED_FACTS:'等待必要事实恢复',FRESH_POSITION:'等待新的合格位置',NEW_VALID_ENTRY:'等待新的有效入场机会',PROFIT_1R_TIER1_CLEAR:'首次1R目标触发清仓',PROFIT_1R_REDUCE:'首次1R目标触发减仓',FIXED_STOP:'固定初始止损',EMA_CLEAR:'EMA技术退出',ADD_PROTECTION:'加仓层价格保护',ORDINARY_REDUCTION:'技术减仓',ENVIRONMENT_FACTS_MISSING:'环境事实不足',TECHNICAL_FACTS_UNKNOWN:'技术事实不足',RECONCILIATION_REQUIRED:'等待对账事实',NEUTRAL:'中性',TREND_UP:'上涨趋势',TREND_DOWN:'下跌趋势',RANGE:'震荡',UNKNOWN:'未知',UP:'向上',DOWN:'向下',MIXED:'结构交错',BREAK_PENDING:'破位待确认',BREAK_CONFIRMED:'破位已确认',STRUCTURE_ENVELOPE:'近期结构包络',STRUCTURE_UPDATED:'结构已更新',REENTERED:'返回区间',BREAK_FAILED:'破位未成立',WAIT:'等待机会',HOLD:'持有',HOLD_NO_ADD:'持有，暂停加仓',WAIT_CONFIRMATION:'等待破位确认',RECORD_ONLY:'日终记录',EXIT_REQUIRED:'需要退出',EXIT_OBLIGATION:'处理清仓义务',REDUCE_OBLIGATION:'保护已有仓位',MANAGE_PENDING:'管理未决动作',CHECK_ENTRY_ELIGIBILITY:'首仓资格已通过',CHECK_ADD_ELIGIBILITY:'加仓资格已通过',LONG:'多头',SHORT:'空头',FLAT:'空仓',OPEN:'首仓',ADD:'加仓',CLOSE:'退出',REJECT:'未通过',CONFIRMED_RANGE_NO_FIRST_ENTRY:'确认震荡，等待趋势机会',REQUIRED_FACTS_UNAVAILABLE:'必要事实不足',ORIGINAL_ENTRY_FACTS_NOT_READY:'首仓条件未齐',REGIME_DISALLOWS_ADD:'环境不允许加仓',WAIT_FRESH_POSITION:'等待新的合格位置',NO_DUPLICATE_ACTION:'已有未决动作，等待处理',BREAK_UP_PENDING:'向上破位，等待确认',BREAK_DOWN_PENDING:'向下破位，等待确认',DAY_END_NO_NEW_EXPOSURE:'日终只记录，禁止新增',RANGE_OPEN_GROSS_LOSS:'震荡持仓开盘毛浮盈亏损',RANGE_THREE_NONPOSITIVE_DAYS:'连续三日非正且开盘仍非正',EXISTING_FULL_EXIT:'既有全清义务继续',EXISTING_REDUCTION:'既有减仓义务继续',ORIGINAL_ENTRY_FACTS_READY:'原首仓事实齐全',FRESH_POSITION_AND_ORIGINAL_ADD_FACTS_READY:'新位置与加仓条件齐全'}
export function label(v:any){return labels[v]??v??'未知'}

export const portfolioStates: Record<string, string> = {
  NOT_STARTED: '组合尚未启动', NOT_REGISTERED: '暂无已登记组合回放',
  STALE_OR_STOPPED: '已停止或状态过期', INTERRUPTED: '观察中断',
  RUNNING: '运行中', SESSION_BREAK: '时段间休市', SESSION_COMPLETE: '本交易日已处理完毕', SESSION_CLOSED: '休市等待',
  WARMING_UP: '正在准备模型', WAITING_MARKET_METADATA: '等待交易日历或主力合约',
  WAITING_OBSERVATIONS: '等待完整行情原件', WAITING_EXECUTION_FACTS: '等待当日执行事实',
  BLOCKED: '启动或运行受阻',
  SCOPE_HANDOFF_PENDING: '等待范围交接',
  HISTORICAL_RESULT: '历史回放 · 窗口结果', OPEN: '持仓', PENDING: '待执行', COMPLETED: '空仓',
}
export const portfolioMoney = (value: unknown) => value == null ? '—' : Number(value).toLocaleString('zh-CN', { maximumFractionDigits: 2 })
Object.assign(labels, {
  PORTFOLIO_DAILY_LOSS: '组合日亏触及上限', PORTFOLIO_VALUATION_UNPROVEN: '持仓估值待核验',
  PORTFOLIO_OPEN_COST_EXCEEDS_DAY_BUDGET: '开仓成本超过日亏预算', PORTFOLIO_MARGIN_LIMIT: '保证金超限',
  ROLLOVER_INTERRUPTED: '换月中断', BUY: '买入', SELL: '卖出', REDUCE: '减仓',
})
