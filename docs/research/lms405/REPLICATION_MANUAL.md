# L.M.S 4.0.5 复刻研究说明

L.M.S 有两条研究路径。[作者计划模式](AUTHOR_STRATEGY.md)使用可定位的公开计划及人工确认，[Near405 独立模式](NEAR405_V1.md)使用行情驱动的近似规则。两者复用关键 K、保护、锁仓、解锁及恢复组件。人工确认回放是研究工具。作者未披露的规则与原账户收益仍待验证。P0–P5 的来源、复算命令和验证结果见本手册。

[LMS-inspired V1](../lms-inspired-v1/RESULTS.md)已归档。

后续第一批重新保护定向取证已收口。新增可评分动作0。烧碱27日夜盘只在21:39这一候选报价标签下能区分区前许可和等触区两条研究路径，实际截图时钟未核定。另复读同版再次锁定、区内锁定和明确等待三个不同动作的来源。 [准入、排除项与检索范围](evidence/SH2701_OCT_CASE.md#重新保护与等待的第一批定向取证)

后续第二批按事前元数据筛查11月24、26日烧碱夜盘，并在结果查询前封存两个候选均无法判断的记录。两窗均未取得当时有效计划和已撤保护的仓位前像，揭盲复查也未取得相应动作原件。准入及评分分母均为0。 [封存判断](evidence/reprotection-blind-batch2-seal.json) · [揭盲与计数](evidence/SH2701_OCT_CASE.md#第二批作者计划盲验)

第二批扩围续验取消品种、实月和日期限制，复检两个本地索引及56组公开检索。鸡蛋和棕榈油找到可定位的4.0.5保护计划，均缺同账户撤保护后仍有原仓的前像。无合格事件，未进入封存决策与揭盲阶段。 [扩大筛查记录](evidence/SH2701_OCT_CASE.md#第二批盲验扩大续验) · [事前条件与检索线索清单](evidence/reprotection-blind-batch2-expanded-intake.json)

JD2607专项复核以2026年5月25日21:17为界，确认两档计划的公开文字，未核到锚点前同账户撤保护空、留原多的记录，也未核定实际使用档位。入组0，后续原件保持未打开。 [JD2607事前核验](evidence/JD2607_PRECONDITION.md)

本轮P1通过作者站内检索补得11月25日烧碱SH2701明确4.0.5的区前或区内保护计划，以及午盘、收盘照片。烧碱、焦煤JM2701和PVC V2701均缺能确定同账户撤掉保护空且原多保留至决策前的证据。入组、判断封存、揭盲和评分均为0，原基线不变。 [事前证据与最小缺件](evidence/P1_REPROTECTION_NOV25_INTAKE.md)

本轮P2串联烧碱10月27日和焦煤10月22–23日的两腿。烧碱在同账户及表完整的条件下支持撤旧保护、沿用原空、夜盘新增保护。焦煤加入23日早盘4.0.5表后，同账户完整口径排除旧多直接留仓，保留早盘前清双腿、早盘后独立开M、夜盘新开空的条件路径。若早盘表的账户范围无法确认，仍保留至多13手旧多的价位解释。作者动作评分分母为0。 [逐腿对齐、条件重放与缺证](evidence/P2_TWO_LEG_CONTINUITY.md)

第三批A完成首个日期外窗口的亏损诊断。42个周期和90次参考开平逐笔对账无差额。参考毛损益−460元，扣除270元假设手续费和1,730元假设滑点后为−2,460元。下一轮最值得检验的是单根5分钟K确认的环境反转是否使部分仓位过早清仓。 [逐笔文件、原因拆分与待验证假设](evidence/P5_HOLDOUT_LOSS_DIAGNOSIS.md)

第三批B完成环境反转退出对照。19个事前封存合约窗口全部通过行情核验，42个共同持仓事件可评分。等待下一根5分钟K确认，配对净差−1,641元，连续路径净差−1,015元，均未通过事前接受条件。 [封存、逐笔及连续结果](evidence/REGIME_CONFIRMATION_BATCH_B.md)

第三批C按四类入场重核A批42个闭合周期和B批原基线81个闭合周期。盘整空分别净亏1,242和680元，毛额分别为−570和+1,280元。B批剔去最大亏损单笔后为+26元，不能据此普遍限制盘整空。日盘确认的盘整空在两批均净亏，剔除各批日盘最大负贡献品种后仍为负，留作唯一后续假设。 [入场归因、未平对账及复算](evidence/ENTRY_DIAGNOSIS_BATCH_C.md)

第三批D完成日盘盘整空的事前封存验证。18个实月窗口可用，12笔低于样本门槛，单笔均值−13.17元，剔除烧碱后为+12.40元。过滤首次入场的全策略净额只改善15元，去最大正差异段后为−291元。保留原基线。 [封存、逐笔与路径对账](evidence/DAY_RANGE_SHORT_BATCH_D.md)

D批补充确认9月25日中秋休市。原脚本把休市日当作交易日，导致前四个有效交易日被整窗排除。补算五个实月后，合并21笔日盘盘整空平均净亏17.71元，去最大亏损品种后平均仍亏4.74元，达到观察假设门槛。过滤版全策略含盯市净额改善229元，去最大正差异段后为−77元，保留原基线。 [日历诊断与补充结果](evidence/DAY_RANGE_SHORT_BATCH_D_SEP21_SUPPLEMENT.md)

近似复刻研究范围已经闭环。P0核对焦煤与烧碱跨图分腿，P1将两案加入九品种对照，P2核对其他品种的等待、暂停、旧仓和新动作。P3用计划、已完成行情与外部证据连续重放。P4分别对照确认时钟、环境和价带。P5冻结规则后验证日期外与跨实月窗口。原版的实际动作、私有公式及账户收益仍无法验收。 [九品种及反例](evidence/PORTFOLIO_REPLAY.md#在九品种入口复算烧碱和焦煤的连续分腿) · [留出结果](#p5留出验证口径)

## P5留出验证口径

正式读取留出行情前锁定研究基线 `9543960f8`。首个日期外窗口为2026年11月16–20日交易日，OI、RU、JM、FG、SA、V、TA、SH、I的2701实月。按统一MDS核对1m与5m完整交易时段及聚合一致性。单合约任一必要周期缺失则整段出具缺口。各窗口从显式空仓开始，独立候选使用原有七根5分钟K暖机，期末未平保留盯市。另行选择的跨实月窗口须先核对独立性再读取。

- 作者计划模式沿用 `lms405_plan_driven_replay.py` 在该提交的实现。计划必须有实月、版本、可查决定时点和当时有效修订。行为分母仅含独立可核的动作、信号及时点，排除测试许可和作者动作回填。没有完整证据则记录缺口，匹配率留空。
- 独立候选固定 `lms-near405-v1` 与原规则hash `ba4a3aa30e499496196bfa36afcd18907e4f4cf5bd50fc6e56cab91d9ef43d07`。分别报告默认无确认和即时测试确认，费用参考阶段只用后者。沿用参考执行内核，实月规格取已有封存源，固定毛损益、假设每边3元加1跳、每边3元加2跳。若缺历史限价、逐日费率或可成交事实，报告仅说明价格和成本敏感性。期间不按结果调整规则。

跨实月先固定焦煤 JM2609 的2026年7月6–10日、烧碱 SH2611 的2026年8月24–28日。选择依据是合约交接记录及现有开发报告未列为这两个实月的案例窗口，两个实月的其他日期已有开发用途，因此这两个窗口用于观察同品种不同交割月和不同日期下的表现。沿用首批规则、暖机和三个成本情景。若精确窗口缺失，保留缺口和原因。作者版本、触发与后续动作证据另行核验。

### 首个日期外窗口结果

九个实月均满足统一MDS完整性与聚合OHLC核验。各有1,725根1m和345根5m，合计15,525根1m和3,105根5m。 [封存覆盖与输入哈希](evidence/portfolio-p5-holdout-coverage-20261116.json)

默认人工确认产生51条建议、0次状态转换。即时测试确认完成42个研究周期、90次单手参考开平操作，出现3次锁定。该窗口没有解锁、回补。各实月独立空仓起步，窗口末均无参考持仓。下表为每个实月各自一手口径，合计是各段净额之和。

| 实月 | 零成本/元 | 每边3元加1跳/元 | 每边3元加2跳/元 |
| --- | ---: | ---: | ---: |
| OI2701 | -250 | -484 | -664 |
| RU2701 | -200 | -730 | -1,230 |
| JM2701 | -270 | -732 | -1,152 |
| FG2701 | -200 | -246 | -286 |
| SA2701 | -20 | -66 | -106 |
| V2701 | 270 | 126 | 36 |
| TA2701 | -30 | -238 | -398 |
| SH2701 | 240 | -90 | -390 |
| I2701 | 0 | 0 | 0 |
| 合计 | -460 | -2,460 | -4,190 |

首个日期外窗口未显示整体交易优势。作者一侧扫描了本地归档索引及公开搜索，无对应五日可核行为记录，行为可评分样本暂为0，匹配率留空。费用为敏感性假设，限价及盘口可成交性未获验证。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_holdout_replay.py --env-file .env \
  --coverage docs/research/lms405/evidence/portfolio-p5-holdout-coverage-20261116.json \
  --output /tmp/lms405-p5-date-holdout-new.json
```

两次只读复算逐字节一致。结果 `output/lms405-p5-date-holdout-20261127/report.json` 的SHA256为 `906a443cf83bf942a9bc7d99bc394713be013b30d7e6bf9878e37258561eda8c`。LMS定向测试714通过、1跳过。

### 烧碱与焦煤跨实月留出

两个留出窗口各通过1,725根1m、345根5m完整交易时段与逐根OHLC核验。合约乘数和最小价格变动取已有实月规格，焦煤为60和0.5，烧碱为30和1。每个窗口独立空仓开始，重放期间无跨月迁仓。 [封存窗口及输入哈希](evidence/portfolio-p5-cross-contract-coverage.json)

| 实月 | 默认建议/转换 | 测试确认闭合周期/参考开平次数 | 零成本/元 | 每边3元加1跳/元 | 每边3元加2跳/元 |
| --- | ---: | ---: | ---: | ---: | ---: |
| JM2609 | 5/0 | 4/8 | -360 | -624 | -864 |
| SH2611 | 7/0 | 5/12 | -360 | -756 | -1,116 |

烧碱出现一次候选锁定，两个窗口均未出现候选解锁和回补，期末两腿均已清空。两窗口在零成本和两个假设成本情景下均为负。收益变化同时涉及合约和日期，无法单独归因给换月。三个情景共60条参考开平记录，时点都严格晚于各自决定可知时间，逐合约损益与已实现毛损益、盯市、手续费、滑点对账一致。

- **焦煤 7月9日。** 作者盘后将1296.5–1305.5称为强弱分水岭，并复述之前提示等待。MDS含夜交易日最高1297.5，日盘最高1297。全交易日只有3根1m收盘落在该区，且上沿未触及。作者所说的分水岭及等待可留作盘面解释，其观察时段、贴区判据及原始提示不可确认。 [7月9日复盘](../lms-source-archive/03-单品种分析/2026-07-09/焦煤/S5318812691861985.md)
- **焦煤 7月10日。** 作者报最低1249.5并称触及空向末档1245.5–1252.5。MDS验证含夜盘的交易日低点确为1249.5，出现在自然日7月9日22:22结束的分钟。22:05结束的分钟首次到达近沿1252.5，远沿1245.5全日未到，7月10日日盘低点为1251。该结果可核对价格路径，不能确认原VPLUS何时给出末档。 [7月10日复盘](../lms-source-archive/03-单品种分析/2026-07-10/焦煤/S5319171629910118.md)
- **作者动作。** 两篇焦煤公开附图均返回403。7月6日午盘、9日和10日收盘汇总仅见搜索节选，未看到可绑定4.0.5和JM2609的逐行持仓。SH2611有8月14日开始更新的公开原帖，8月24–28日未定位同实月的事前计划或持仓。两案可评分动作均为0，原仓退出、撤保护和重新入场的实际条件仍未知。 [烧碱跟踪交接](evidence/SH2701_OCT_CASE.md#烧碱260926112701的公开跟踪交接)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_holdout_replay.py --cross-contract --env-file .env \
  --coverage docs/research/lms405/evidence/portfolio-p5-cross-contract-coverage.json \
  --output /tmp/lms405-p5-cross-holdout-new.json
```

两次跨实月只读复算逐字节一致，首批九品种日期外结果回归逐字节一致。跨实月定稿 `output/lms405-p5-cross-holdout-20261127/report.json` 的SHA256为 `21f044c1680d5bf9b00cdfd1540d5f07e1303fd8df08802051b1aa97b58c6cb9`。

## P4独立价带生成、更新与作废

沿用近似策略最近六根已完成5分钟K的价格区间，比较21:00前冻结与开盘后逐根重算。以同实月、开盘前已知且已生效的空头计划为对照。只有明确标为保护的作者价带参与数字比较。冻结区间的作废定义为完成K首次收在上沿或其上方，研究中作废后不恢复。该定义和滚动方式均为近似研究假设。

九品种三晚共生成27个开盘区间，12个可与作者保护带配对。8个有交集或端点相接，两端完全一致为0。下沿、上沿绝对误差中位数分别为7.5和6个最小价位。开盘后35分钟共有133次端点变化，12个冻结区间触发空头上沿作废。烧碱10月27日夜盘生成1477–1496，作者保护带为1490–1501，生成上沿在21:30完成K后触发作废。保留六根K区间作为独立候选。观察到的误差和更新频率支持继续保留价带人工输入模式，作者生成及作废公式仍未知。 [作者计划与品种对照](evidence/PORTFOLIO_RECONSTRUCTION.md#九品种环境分类与盘后计划对照)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-generated-ranges --env-file .env --output /tmp/lms405-generated-range-new.json
```

只读MDS复算逐字节一致。定稿 `output/lms405-p4-generated-range-20261127/report.json` 的SHA256为 `e269317cae655ab890ad212c07d0680f99e211f56d55bda627159d62da59edc9`。LMS定向测试714通过、1跳过。全批使用已见开发行情，作者动作评分分母为0。

### 最近局部高点能否作为空单保护带

作者的方法说明把水平区间与最小阻力相联。JM2701的9月2日示例还把已有的抵抗区提升为回调中断区，说明保护带涉及前一区间的用途及当前进度。先测试其中可计算的一环，最近局部阻力是否单独就足以接近保护带端点。以下上影取法是研究假设，价带随进度换档另需证据。 [作者方法说明](https://www.sina.cn/news/detail/5191279529168105.html) · [焦煤抵抗区升档](https://www.sina.cn/news/detail/5338740245135941.html)

固定与基线相同的最近六根已完成5分钟K。取最近一个严格高于左右邻K的局部高点，三根K须连续，右侧K须在评估时点前已可知。区间取该K实体上沿到最高价。若没有已确认高点、无上影或后续完成K已收在高点或以上，则该口径不生成价带。只与原报告中明确标作空单保护的作者带配对，区间分水岭、目标与待重评均不作数字标签。

| 同一组开盘对照 | 六根K区间 | 最近局部高点上影 |
|---|---:|---:|
| 27个九品种开盘窗口有输出 | 27 | 16 |
| 12个明确保护带有数值可比较 | 12 | 7 |
| 在共同7组中，两区相交或端点相接 | 5 | 3 |
| 在共同7组中，两端完全相等 | 0 | 0 |
| 在共同7组中，下沿／上沿绝对误差中位数 | 7／5跳 | 9／9跳 |

例如烧碱10月27日计划1490–1501，局部高点代理给1488–1491，下沿更近，上沿偏差扩大。玻璃10月23日计划829–836，代理给839–840，失去基线原有的区间交集。共同样本的覆盖和两端误差都未支持替换。样本是已见开发窗口，保留有价带时的作者输入和原六根K独立研究口径。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-resistance-pivots --env-file .env --output /tmp/lms405-resistance-pivot-new.json
```

同一套只读行情复算两次逐字节一致。原 `--compare-generated-ranges` 输出与冻结报告一致。新报告在 `output/lms405-p4-generated-range-20261127/resistance-pivot-comparison.json`，SHA256为 `44d14f5cb42c30cf04dc84579021b57b45e971fd515ff68d05d5c2914c0a34f5`。报告记录逐案端点误差和覆盖数量，作者动作评分分母为0。

### 已公布强侧进度与保护区换档

复查焦煤9月2日1723–1749抵抗区升档的原帖及其前版VPLUS。公开检索只取得事后升档说明，Chrome连接超时，前篇和盘中生效时点仍未知。另取本地已归档、能核对前后两版保护用途的铁矿、玻璃、橡胶、烧碱，固定10月26日和27日两个交易日。前一晚计划从可见发布时间的显示分钟结束后使用，下一篇常规计划只给出保留或换档的标签。当前可见版的历史编辑与系统子版本未逐条证实。 [焦煤升档正文](https://www.sina.cn/news/detail/5338740245135941.html) · [23日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-23/A5357264059367516.md) · [23日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-23/A5357264793370945.md) · [26日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-26/A5358325549629506.md) · [26日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-26/A5358325972992140.md) · [27日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-27/A5358686423089344.md) · [27日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-27/A5358686695981271.md)

用旧计划明列的空向首档和可见后续档，分别核对完成分钟的首次最低价达到或低于端点、分钟范围覆盖端点，以及首次严格收低。比如烧碱10月27日交易日首根夜盘分钟已在1520以下，直到白盘10:46才见分钟范围覆盖1520。两种事实分开记录。

| 有判别力的案例 | 旧计划价格进度 | 下一篇常规计划 |
|---|---|---|
| 铁矿I2701，10月27日交易日 | 达到并收低于近沿662.5，整日未到远沿654 | 保护区仍为667–671 |
| 玻璃FG2701，10月27日交易日 | 09:02完成K严格收低于首档825，日低823，第二档814–821未到 | 保护区仍为829–836 |
| 烧碱SH2701，10月26日交易日 | 当次已列空向点1543于10:12严格收低 | 1595–1603改为1516–1529 |
| 烧碱SH2701，10月27日交易日 | 1506远沿和1498扩展点均已严格收低 | 1516–1529改为1490–1501。中间另有前推说明，新保护价带当时未列明 |
| 橡胶RU2701，10月27日交易日 | 第一档走完，第二档远沿19220于10:37达到，此后没有完成分钟严格收低于19220 | 19530–19680改为19360–19405 |

八组中三组换档、五组沿用。只看首档近沿会多报两次，要求首档远沿达到或严格收破仍会把玻璃误判为换档。「当次可见旧目标全部达到远沿」在三组换档中满足，五组沿用中均未达到，因而与八个已见标签相符。若要求全部远沿严格收破，则漏掉橡胶。本次按相邻常规VPLUS快照取标签，烧碱10:37、17:33和21:57的中间说明未纳入对照端点，盘中旧带何时失效仍未知。市场环境和保护用途也须独立核对。 [烧碱日盘说明](../lms-source-archive/03-单品种分析/2026-10-26/烧碱/WRotf7lKhl.md) · [夜盘中间修订](../lms-source-archive/03-单品种分析/2026-10-26/烧碱/WRouYm67Bc.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-protection-revisions --env-file .env --output /tmp/lms405-protection-revisions-new.json
```

本地MDS共复算2,760根实月1分钟K，逐端点在可知边界两侧核对价格前缀。两份新输出逐字节一致，以前两份价带报告分别重算一致。新报告在 `output/lms405-p4-generated-range-20261127/protection-revision-progress.json`，SHA256为 `f8a3454a535cd2df9d0bd6b165c09d00fc1ef5d2e33331b9d45b39212fb98e32`。作者实际动作样本为0。

### 10月22至23日保护区换档反例

保留「旧计划所有已列空向目标都达到远沿」候选和原判别口径。读取当轮行情前锁定11个实月和10月22、23日两个交易日，六篇相邻常规计划均已归档。逐对要求同实月、两版都有明确的空单保护区、前版有可计算空向目标。22组中纳入9组、排除13组，逐对记录原因。铁矿22日的中断区与明确保护说明存在量级冲突，焦煤23日的新计划只有另一方向的明确防御，均排除。日期未用于上一节候选比较，所用归档曾读，属于已有材料的跨窗复核。 [21日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-21/A5356507058536457.md) · [21日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-21/A5356507360788540.md) · [22日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-22/A5356884629782554.md) · [22日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-22/A5356884885635211.md) · [23日常驻](../lms-source-archive/01-VPLUS每日复盘/2026-10-23/A5357264059367516.md) · [23日备选](../lms-source-archive/01-VPLUS每日复盘/2026-10-23/A5357264793370945.md)

9组中6组换档、3组沿用。全档远沿条件给出4次换档、5次沿用，与实际相符7组。4组满足条件时都换档，尚未找到全部达到远沿后仍沿用的样本。另有2组未满足条件却已换档，因此全部达到远沿不能作为换档的统一必要条件。

| 反例 | 旧强侧进度 | 下一篇常规保护带 |
|---|---|---|
| 烧碱SH2701，10月23日 | 最低1577，未到旧计划唯一明确的1543。19:07作者明确说4.0.5继续做该品种，优先移动止盈与跟踪锁定回撤，弱侧待更新 | 1610–1632改为1595–1603，19:28发布 |
| 橡胶RU2701，10月22日 | 第一、第二档均达到远沿，第三档19320–19420最低仅到19425。第三档在原计划是前两档完成后才观察的扩展情景 | 19575–19685改为19530–19680，18:19发布。该品种的4.0.5子版本仍待独立确认 |

即使把橡胶的条件扩展档排除，烧碱仍足以反证。价格未到强侧目标时，烧碱公开说明已把管理重点转到锁定回撤。保护用途、弱侧变化和已发的更新计划须继续分别观察，候选条件未进入默认策略。 [烧碱19:07原帖归档](../lms-source-archive/03-单品种分析/2026-10-23/烧碱/WRo1A1rN9b.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --transfer-protection-revisions --env-file .env --output /tmp/lms405-protection-revision-transfer-new.json
```

本地MDS共复算2,865根实月1分钟K，两次输出完全一致，上一节八组报告复算也一致。选样记录与报告分别位于 `output/lms405-p4-generated-range-20261127/protection-revision-transfer-selection.txt` 和 `output/lms405-p4-generated-range-20261127/protection-revision-transfer.json`。SHA256分别为 `a09d8442df4fe478806aa8f094b0e4389fe06c1d9697a8a93ce83657b3270ff9`、`03a6958199742b776a5559ede8a071150f53a5bdfa777f3b066ba99a2d651824`。作者实际动作可评分样本0。

### 强侧目标未走完时的旧弱侧边界

固定前两节17组输入和相邻常规计划标签。逐案核对旧计划明列的**抵抗区**与**空单保护区**，确认来源及行情指纹。分别记录完成分钟价格范围首次与区间相交、首次严格收过近沿、首次严格收过远沿。新收破要求相邻两个完整分钟的收盘从不高于边界移到边界上方，交易段首根不计穿越。行情只取旧计划可知后、下一篇计划公开前的完整交易日。此处比较下一篇公开计划是否换档，作者盘中改档和交易时刻仍未知。

旧强侧目标未全部达到远沿的子样本有10组，含开发窗口5组沿用，10月22至23日窗口2组换档、3组沿用。下表每列为对应状态下观察到该现象的组数。条件扩展档按原报告保留。

| 旧弱侧观察 | 换档中出现（共2组） | 沿用中出现（共8组） |
|---|---:|---:|
| 触及抵抗区 | 2 | 7 |
| 新收破抵抗近沿 | 2 | 4 |
| 新收破抵抗远沿 | 2 | 5 |
| 触及保护区 | 2 | 8 |
| 新收破保护近沿 | 2 | 5 |
| 新收破保护远沿 | 1 | 6 |

同为10月23日交易日，烧碱SH2701于前夜21:05首次严格收过旧保护近沿1610，全日无新收破远沿1632，晚间常规计划改为1595–1603。玻璃FG2701于前夜21:03首次严格收过近沿829，白盘13:36又新收过远沿836，晚间仍沿用829–836。橡胶与生猪同一天也有收过旧保护近沿却沿用的例子。将任一观察单独用作强侧欠进度时的换档条件，都会误报沿用；保护远沿还漏掉烧碱。烧碱作者19:07明确把重点放在移动止盈和跟踪锁定回撤。下一步优先找同时披露保护任务变化与前后两版价带的案例，确认是否先改变了保护用途，再确定新区。 [旧烧碱与橡胶计划](../lms-source-archive/01-VPLUS每日复盘/2026-10-22/A5356884885635211.md) · [玻璃旧计划](../lms-source-archive/01-VPLUS每日复盘/2026-10-22/A5356884629782554.md) · [烧碱19:07说明](../lms-source-archive/03-单品种分析/2026-10-23/烧碱/WRo1A1rN9b.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-weak-side-revisions --env-file .env --output /tmp/lms405-weak-side-revisions-new.json
```

复用5,625根实月1分钟K，逐案检查首次事件可用边界前后的前缀结果。报告位于 `output/lms405-p4-generated-range-20261127/weak-side-revision-comparison.json`，SHA256 `64d1341ea95eff323951e24c18164bb846565d7f6d270dc68ae188447ad7764b`。这些窗口均已用于研究，作者动作可评分样本0，候选未合入基线。

### 保护优先、首个警告和正式保护带

在前述冻结窗口内补核三段公开顺序，分别记录管理重点、更新预告、首个警告和明确保护带。下表为北京时间的显示发布时间，复算从显示分钟结束后才使用来源。

| 交易日与合约 | 中间说明 | 常规保护带前后变化 | 可用证据 |
|---|---|---|---|
| 10月23日 SH2701 | 19:07明确4.0.5，优先移动止盈和跟踪锁定，预告更新弱侧 | 1610–1632 → 19:28发布1595–1603 | 先公开说明保护任务，21分钟后公布新区。两篇间该交易日无分钟K，旧带停用时刻未披露。 [保护说明](https://weibo.com/1885745060/Ro1A1rN9b) |
| 10月23日 LH2701 | 19:01称强侧意义较小，重点按弱侧移动止盈 | 9855–9970 → 19:28仍为9855–9970 | 管理表述相近，保护数字可以沿用。该合约本帖子版本未明确，作为方法对照；弱侧抵抗区和M区另有更新。 [生猪说明](https://weibo.com/1885745060/Ro1xzmET9) |
| 10月26日 SH2701 | 10:35强调移动止盈与跟踪锁定，10:37才公布1546–1556首个警告，称突破后准备锁定 | 1595–1603 → 17:45公布1516–1529 | 警告区和正式保护区有独立用途与发布时间。两帖适用的系统版本和实际执行仍待确认。 [10:35保护提醒](https://weibo.com/1885745060/Roqvu4VM9) · [10:37首警](https://weibo.com/1885745060/RoqwqpfSc) |

烧碱26日的警告发布后，至当日收盘有141根严格起于可知时刻之后的完整分钟。10:43首次与警告区相交，10:47收1546，10:48首次严格收过近沿至1548。整个观察窗最高1548，未触远沿1556，也未触此前公开保护区1595–1603。首次触区、近沿收破、远沿收破给出不同的准备条件，作者采用哪一档及其确认周期继续记未知。17:45才公布的1516–1529未参与白盘判读。现有证据支持复刻时保留独立的警告观察，旧带撤销或执行许可需要额外证据。 [23日常规计划](../lms-source-archive/01-VPLUS每日复盘/2026-10-23/A5357264793370945.md) · [26日常规计划](../lms-source-archive/01-VPLUS每日复盘/2026-10-26/A5358325972992140.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-protection-priority --env-file .env --output /tmp/lms405-protection-priority-new.json
```

三个交易日窗口共915根实月1分钟K，行情指纹与冻结报告相同。新报告在 `output/lms405-p4-generated-range-20261127/protection-priority-timeline.json`，SHA256 `be8db6555341acfc29014791fb71e92b5cad2cb86bdc3ff8d028e96864b69f6a`。作者动作可评分样本0。下一步优先找同版、盘中明确区分「准备」与「最终锁定」并点名所用价位端点及确认周期的原帖。

在烧碱SH2701和鸡蛋JD2612的盘中来源上进一步核对警告后的形态时序。鸡蛋10月20日作者说明反弹中断可保留原惯性，10月22日另行明确抵抗3151–3169、反弹中断3193–3201和M区3239–3270。两篇鸡蛋以及烧碱首警帖均未明确对应动作的4.0.5版本，作为待验证的流程证据。公开复查未取得鸡蛋11月13日独立全文、形态标注或同版执行回报。 [鸡蛋10月20日](https://www.sina.cn/news/detail/5356051274929358.html) · [鸡蛋10月22日](https://www.sina.cn/news/detail/5356775440386223.html) · [鸡蛋11月复盘](https://www.sina.cn/news/detail/5365839312453793.html)

| 交易日与合约 | 价格时序（北京时间） | 既有四种周期搭配的观察 |
|---|---|---|
| 10月26日 SH2701 | 10:43触警告区，10:48新收破近沿 | 上午同一交易段无形态确认。跨午休才出现13:47的一分钟候选，单列其时间。 |
| 10月22日 JD2612 | 11:21新收破抵抗近沿，11:23再过远沿，11:26同根收过反弹中断区两沿 | 上午同一交易段无形态确认。若沿用上午条件，午后的第一条5→1候选要到13:46。该分钟还首次新收过M区近沿，无法把它当成已知M突破之后的确认。 |
| 10月22日 JD2612，午后M区 | 13:34触区，13:46新收破近沿；远沿未收破 | 5→1的第一个严格晚于13:46、形态也从其后新开始的候选在14:37。5→5只要求确认晚于13:46会纳入13:50，要求形态也从其后新开始则推迟到14:40。 |

四种搭配固定为1→1、5→1、5→5、15→15。以显示分钟结束后才使用公告，比较相同完成时刻、独立的较晚确认、形态也从条件可知后开始，逐个时点核对严格前缀。内包形态和母K必须同段相邻，跨午休候选仅列为观察。两合约共570根1m、114根5m和38根15m；烧碱1m指纹与上一节相同。报告两次复算一致，作者动作可评分样本0。研究输出 `output/lms405-warning-confirmation-20261128/verified.json`，SHA256 `655f22960a516129f8bb0c06511aaabd270396f2781478f1e48b2317450a05a1`。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_protection_timeframes.py \
  --warning-confirmation --env-file .env --output /tmp/lms405-warning-confirmation-new.json
```

[九品种同刻触区对照](evidence/PORTFOLIO_REPLAY.md#首次触区与形态同刻完成的对照)将同一问题落到明确用途的保护带。允许触区与形态完成同刻可知后，1→1仍为10条价格候选，5→5仍为4条。每条候选及其可知时刻逐组相同，联合口径保留为价格研究条件。

[保护依据的前缀修复](evidence/PORTFOLIO_REPLAY.md#锁定依据的实时前缀与预定评估时点)将信号派生依据的可知时点绑定到信号自身，只有预定5分钟评估K实际完成后才可提出测试锁定。验证了复市首根、缺失预定K、价带改版，以及从实时前缀续跑。原近似基线与冻结报告保留。

[确认K内部首次触区](evidence/PORTFOLIO_REPLAY.md#首次触区发生在多分钟确认-k-的哪一段)发现一条能区分时间口径的橡胶候选。10月22日RU2701首次触区发生在21:15–21:30的15分钟确认K内部，确认后的完整分钟价格与4.0.5图中开均相容。是否采用开盘独立pinbar以及实际许可时刻仍未知。

[橡胶21:25至21:30的手数上界](evidence/PORTFOLIO_REPLAY.md#2125触区至2130确认之间最多能形成几手)进一步约束了两条竞争路径。若20手全部在21:25触区可用后建立，21:30确认前至多3手，两条路径的完整分钟价格首次都在21:53结束后容纳整腿开均。需要带时标的买开回报才能选择路径。

## P4环境分类与降周期候选

九品种沿用现有三晚开发窗口。19个作者明确盘整或空头标签用六个开盘判读点比较。滚动环境首点相容12/19、六点均相容2/19、有翻转17/19。沿用日盘环境为7/19、7/19、0/19。等连续两个同类开盘判读后切换为7/19、3/19、14/19。固定及两票口径降低翻转，但首点与归档说法相容的次数减少。作者并未逐时点标注环境，三组均保留为研究对照。 [九品种归档标签与时点](evidence/PORTFOLIO_RECONSTRUCTION.md#九品种环境分类与盘后计划对照)

另复算烧碱、焦煤、PVC的五条分钟恢复候选。环境取形态开始前已经可知的最近六根5分钟K，确认前另读一次。烧碱14:08候选由空头转盘整；焦煤14:41由盘整转空头；两次判断阶段不同。仅用整日收缩会放行五条，包括PVC两条作者已明确未解锁的候选。合并同向环境和整日收缩仍会放行PVC 09:33。合并同向环境和超ATR只留下烧碱14:08，两个焦煤候选也被挡。烧碱及焦煤的实际降周期与许可未获证实，这些门槛仅作过滤敏感性比较。高波动保护和锁后恢复继续独立检查。 [既有降周期及PVC负例](evidence/PORTFOLIO_REPLAY.md#分钟恢复的波动与降周期条件)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_portfolio_environment_audit.py \
  --compare-admission --env-file .env --output /tmp/lms405-environment-admission-new.json
```

两次MDS只读复算逐字节一致。原环境报告与分钟波动报告逐字段一致。定稿 `output/lms405-p4-environment-20261127/report.json` 的SHA256为 `3a730d512a7f0bd015e9875d1450a2cb07d40f1a4c9579f07f51e3092c6149cd`。LMS定向测试713通过、1跳过。

## P4关键K穿越、收盘与失效对照

复用菜油OI2609、铁矿I2701、烧碱SH2701和焦煤JM2509四个既有开发窗。对1→1、5→1、5→5、15→15逐项使用同样的母K、形态、连续时段和下一形态周期确认窗。高低价严格越过形态边界，以及收盘严格越过形态边界分别输出。两者均只在对应K已完成后可知，分钟高低价不能推定分钟内成交次序。

按品种和周期累计25次穿越。其中7次同根严格收盘确认，1次较后严格收盘，17次在可观察的确认窗内没有收盘确认。跨周期可能观察同一价格路径，这些计数只用于区分条件。2025年7月22日焦煤5→1的1026.5边界于09:11已穿越，09:12才严格收越。2026年6月3日菜油5→1于14:11收盘确认、14:12回到边界或反侧。区外确认后的复位只在同一形态窗的剩余连续确认周期内观察，本批能观察到该过程的周期配置是5→1。

研究模式继续保留严格完成K收盘作为默认确认。区内穿越保留对照，进入日常回放前需绑定独立粒度和许可。该结果仍无法识别作者BBB的真实确认、失效规则及4.0.5适用配置。四个窗口均为开发证据。 [旧关键K样本准入](evidence/KEYBAR_IDENTIFICATION_20261028.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_protection_timeframes.py \
  --compare-confirmations --env-file .env --output /tmp/lms405-p4-confirm-new.json
```

两次MDS只读结果逐字节一致，原关键K报告逐字段一致。定稿 `output/lms405-p4-confirmation-20261127/report.json` 的SHA256为 `00f2fcefa9984e7a6e4d5c25ce2b064e79e2fc349315d49a2455451368ccad94`。LMS定向测试711通过、1跳过。

## P3计划驱动连续回放

首个入口沿用原仓、保护与独立M的三类数量。每次评估从上一有效仓位出发，公开路径要求当时可知的最新修订及对应动作，形态开始早于计划或旧仓时不参与。计划可明确过期时点，最新计划过期时等待新修订。独立原仓清理和独立M退出使用另一个绑定到请求及许可的身份。研究中，作者计划是否实际按此范围和有效期工作仍未知。

烧碱首案使用10月27日已取证的午盘双腿作条件前像，由旧计划及14:08恢复候选接到新发布计划及21:21提前保护候选。只给公开输入时，两次均保持原投影。用分别绑定当次证据、当前仓位和计划的测试许可时，原空20持续，保护多从20撤至0，夜盘再到20。两个腿操作属于研究投影，作者动作评分分母为0。报告含修订出处、形态与确认周期、条件获知、许可身份及前后分腿。 [烧碱前序证据](evidence/SH2701_OCT_CASE.md#同一持仓路径核对午盘收盘和夜盘)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
  --output /tmp/lms405-sh-plan-driven-new.json
```

两次生成逐字节一致，定稿 `output/lms405-plan-driven-sh-20261127/verified.json` 的SHA256为 `2b2cee4f75250ef2e5681bd4e93111a2499e799d8a5686213e33913ed7287490`。全链测试还覆盖首次进入、提前保护、补足、开独立M、恢复原方向、分别退出、暂停及新计划回补。修订有效期和信号优先级仍按各案可知证据处理。下一批接行情候选生成与输入映射，再补焦煤的跨交易日及部分换腿。

### 从作者计划和行情生成首次入场候选

`--market-request` 现接收 `ENTER_TREND` 和显式 `entry_route`。起点须为空仓、未有尝试。`IN_BAND_SIGNAL` 要求指定方向的新完成K确认收在入场带内。`BREAK_THEN_SIGNAL` 要求完成1m新收越，之后才开始形成新的方向形态。`BREAK_PRESSURE_THEN_SIGNAL` 额外要求破位后回探边界并重新收回突破侧。两种右侧路径都要求确认仍处突破侧，下一档参考此前或同一完成分钟已触及时停等。跨激活时刻的分钟可以保守阻止追价，不能建立突破。休市断开突破与回踩路径。`DO_NOT_CHASE` 要求当次计划未给入场权限，输出等待。

价带用途、方向、周期和下一档参考由输入明确声明。公开正文按原发布分钟结束作回看代理，历史修订未验证。左侧把作者的「附近」收窄为区内确认，右侧以新收越或回踩后再次收在同侧近似。下一档触及停止等候和许可时效均是研究约束。候选须经本次独立许可才改变仓位，许可必须在请求到期或下一根1m可知时刻两者较早者之前进入评估。历史回放不推定分钟内成交顺序。

| 样本 | 北京时间与核对结果 | 无许可投影 |
|---|---|---|
| PVC左多，5045–5074 | 10月27日10:45结束的5m形态，10:46用1m收5071确认 | 只输出待许可，保持空仓 |
| PVC右空，5055–5074 | 09:13收破5055，09:15确认回踩近似，09:16到达下一档5045。此前无同时满足条件的新5→1确认 | 无入场建议 |
| PVC右多，5195 | 27日夜盘22:07首次严格收过5195，22:14之前未出现满足条件的新5→1确认 | 无入场建议 |
| 烧碱防守，1653–1667 | 22日09:30发布继续防守及不追空，显式未给新空入场许可。以空仓前像检查是否错误生成新空 | 等待 |

前三案取当前可读常驻VPLUS，其历史修订、实际仓位与成交未获证实。烧碱取单品种公开说明，子版本未知。 [PVC来源和三个分支](evidence/V_TA_CASE.md#pvc-的三条路径) · [烧碱不追空](../lms-source-archive/03-单品种分析/2026-10-22/烧碱/WRnOnrllRX.md)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-request docs/research/lms405/evidence/plan-first-entry/pvc-left-long.json \
  --output /tmp/lms405-pvc-left-entry-new.json
```

同目录四份输入可各自复算。四份报告在 `output/lms405-plan-first-entry-20261127/`。两次只读复算逐字节一致，原烧碱两份保护与恢复报告逐字节一致。定向用例另外覆盖目标同分钟、计划生效的重叠分钟、晚许可过期、期后前缀及有效测试许可。作者动作可评分样本仍为0。

### 从作者计划和行情生成独立M入场候选

`--market-request` 和 `--market-sequence` 可通过 `ENTER_COUNTER_M` 检查反向短线的右侧候选。需要已有原方向尝试、当前没有M仓、当前计划明确列入该动作。`band` 给定中断参考，上沿用于抓多、下沿用于抓空。`BREAK_THEN_SIGNAL` 复用现有时序，要求在同一交易段内先出现新的完成1m收越，之后才形成新的反向关键K，确认仍在中断边界外。进入下一价格节点后停止追价，节点作为显式输入。独立请求也可用 `DO_NOT_CHASE` 表达计划没有许可时的等待。成交手数、角色变更及退出继续另证。市场候选经精确绑定的独立确认后，仅增加M数量，原仓和保护腿各自保留。

作者10月22日JM2701计划明确说反弹中断后才用多VPLUS抓M。当前正文列中断及提前保护1382.5–1397.5、M区1410.5–1420。计划的历史编辑、原仓是否延续至次日、作者实际VPLUS与准入仍未确认。按当前可见计划，把22日双腿快照用作单位情景的前像，假设延续至次日开窗。复算两种边界用于识别严格候选遗漏，比较用到的1410.5仍标为M近沿替代标尺。 [作者计划现有归档](../lms-source-archive/01-VPLUS每日复盘/2026-10-22/A5356884629782554.md) · [明确跳过的焦煤负例](https://www.sina.cn/news/detail/5341270434121818.html) · [早盘持仓证据](evidence/P2_TWO_LEG_CONTINUITY.md#追查焦煤早盘表的账户及筛选范围)

| 10月23日日盘候选，北京时间 | 5分钟形态、1分钟确认 | 5分钟形态、5分钟确认 |
|---|---|---|
| 中断上沿1397.5 | 价在界外开窗，窗口内无新收越，无候选 | 无候选 |
| M近沿1410.5仅作敏感性比较 | 09:26新收过，09:43收1415.5，待独立确认 | 09:26新收过，09:45收1414.0，待独立确认 |

两组使用同一个1420的停止追价参考，10:35结束的分钟首次达该节点。首次显示候选的敏感性结果无法认证作者09:43或09:45开仓。早盘表账户范围仍未知。独立重放无确认时均维持原空20和原保护多20。方向镜像、独立许可、候选可知时钟、确认时同根触达目标、已有M仓阻止重复开仓、原仓与保护数量不变均有定向验证。

```bash
dir=$(mktemp -d /tmp/lms405-counter-m-entry.XXXXXX)
input=docs/research/lms405/evidence/plan-counter-m-entry/jm-oct23.json
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-request "$input" --output "$dir/author-interruption.json"
```

将输入另存，并分别修改 `confirmation_period` 为5，或把 `band` 设为 `["1410.5", "1410.5"]`，复算其余三个组合。截止时间含收盘已完成1m。两次只读复算逐字节一致，本地结果位于 `output/lms405-plan-counter-m-entry-20261127/`。改动前后的烧碱、焦煤原计划案例逐字节一致，LMS定向测试726通过、1跳过。作者动作评分分母为0，独立近似基线保持原版本。

跨时段对照中，承接焦煤前夜中断可解释早盘有4个几何候选，但前夜已触及1420，若目标触及也在同交易日延续，这4个都会被过滤。菜油承接保护边界下破可得到早盘信号，事前M目标缺失使最终筛选仍不可判定。研究入口继续要求本段新穿越，跨段和目标有效期保留为待验证候选。 [跨时段对照与复算](evidence/COUNTER_M_STUDY.md#中断和目标触及跨时段的有效期)

开盘首分钟也可单列为新中断候选。菜油以10230为前低代理得到的四个几何时点，与承接作者保护带下沿10273的前夜中断完全相同，暂无材料裁决。焦煤和橡胶对照没有新增候选。 [开盘分钟对照与复算](evidence/COUNTER_M_STUDY.md#首根开盘分钟能否建立新中断)

追加四个实月对照后，因全日承接增加的五个几何都来自日盘中断。把九个交易日限定在09:00–10:15后，OI2609两种边界解释仍给出相同时点，JM2701前夜承接的四个候选仍被同交易日目标触及过滤，隔夜承接尚无新增可评分动作。 [首段日盘复算](evidence/COUNTER_M_STUDY.md#只看首段日盘的隔夜承接检验)

焦煤10月23日的早盘缺行仍未知。仅核价格时，四个早盘候选均可容纳早图前的整腿形成，也允许早图后重新建立。若要求等10:38才换腿，旧保护多至多留12手，假设早图空仓还会排除五个补发图报价分钟。 [早盘与补发图数量约束](evidence/COUNTER_M_STUDY.md#焦煤早盘候选与后来可见多仓的数量约束)

普通M和极端M是两档行情。五案对照中，焦煤10:40的近沿后形态确认前已到极端远沿，远沿突破后无新形态。10:38仍是纯价格代理，另一次参与需要独立证据。 [分档与短线候选](evidence/COUNTER_M_STUDY.md#普通m目标达到后的极端m)

焦煤同开均多腿的条件复算又排除一条路径。若14:19才退出，收盘前的完整分钟价格无法形成同开均的新20手。两图确为同账户且替换都发生在14:19之后时，补发图里的多腿至少留8手。实际短线腿的身份和退出时点尚未确认。 [短线退出与留仓](evidence/COUNTER_M_STUDY.md#焦煤同开均长腿跨越极端m后的管理)

### 从作者计划和行情生成退出及回补候选

退出使用 `CLEAR_TREND` 或 `EXIT_COUNTER_M`，并显式声明 `exit_role`。`DIRECTIONAL_TARGET` 要求完整1m的价格实际覆盖顺向远沿，之后新形成的反向形态再完成确认。默认只观察当前仓位前像之后的触价。仅原仓退出可显式启用 `inherit_observed_target`，承接同一交易日及该计划生效后较早的目标观察。它只承接价格事实，始终要求仓位已知后形成新的反向形态。原仓当时是否已在账户中需另证。`ADVERSE_EXIT` 按明确给出的退出带，用完成1m严格收过逆向端点确认候选。触及保护带、价格恰好等于风险端点或没有可信仓位前像时，均无法据此生成原仓退出。

原仓清理只处理整个原仓及其保护腿。独立M按该仓自己的方向核对退出边界，单独退出，数量不超过该腿。撤保护继续由 `RECOVER_ORIGINAL` 处理。`REENTER_TREND` 要求原仓、保护和M均为零，并且已有至少一次参与，另有允许再次参与的当前计划及空仓后新触发。沿用区内确认或右侧突破路径。候选只在本次许可后投影，迟于请求到期或下一根1m可知时刻的许可无法沿用旧候选。

| PVC V2701 条件试验 | 行情结果，北京时间 | 默认投影 |
|---|---|---|
| 承接前夜观察到的5180目标 | 10月23日21:32触及目标，26日10:50反向确认，收5175 | 保留原多40，待退出许可 |
| 从当前已知仓位开始重新观察5180 | 26日10:49触及目标，11:12反向确认，收5115 | 保留原多40，待退出许可 |
| 以26日止盈后已全平为前提，再用新计划验证回补 | 27日10:46在5045–5074内收5071，形成新多候选 | 仍空仓，待独立回补许可 |

PVC退出是把已归档多向目标和反向形态组合的研究假设。23日VPLUS正文提到5.0的长线持仓，未披露该目标是4.0.5清仓线。26日止盈自述未证实全部退出，回补输入的空仓也是假设。退出与回补是单独试验，未串成作者实际同账户流水。独立M逆向退出、原仓清理后仍留M、旧仓未清完则回补被拒由定向场景验证。玻璃940–946的弱侧极端M继续保留为风险观察，未作为原空退出带使用。 [PVC退出及回补对照](evidence/V_TA_CASE.md#pvc-白天旧多止盈的候选时钟) · [玻璃止盈反例](evidence/FG_SA_PAIR_CASE.md#玻璃止盈反例与随后回补时钟)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-request docs/research/lms405/evidence/plan-lifecycle/pvc-target-fresh-only.json \
  --output /tmp/lms405-pvc-exit-new.json
```

三份行情报告在 `output/lms405-plan-lifecycle-20261127/`。两次只读复算逐字节一致，四份既有首次进场报告及两份离线烧碱、焦煤计划案例逐字节一致。作者动作可评分样本仍为0。

### 连续行情和仓位回放

`--market-sequence` 读取 `lms405-plan-market-sequence-v1`。每次只给一个实月和一个初始仓位。`steps` 按时钟声明互不重叠的行情窗口、动作、数量及预期计划ID，后续窗口的仓位总是取上一窗口的结果。窗口先核对当前计划及仓位，再从完成K生成候选，并在许可实际可知时重新核对最新修订。计划已暂停、换版、到期或仓位不符合动作要求时保留仓位。较早目标可在已声明承接的退出试验中作为价格观察，新形态仍须出现在仓位可知后。各次候选在下一根1m可知时或明确到期时失效，取较早者。

支持提前保护、常规保护及补足。补足只在已有部分保护时查指定带内的反向确认，数量必须恰好补齐原仓与保护之差。已有保护的状态不能以提前保护重开；撤腿还是回补按各自当前仓位判断。许可为独立记录，只能为对应窗口和当前作用域生效；示例测试许可单独保存，普通输入默认没有许可。

| 条件试验 | 默认无许可 | 明确提供两份测试许可 |
|---|---|---|
| SH2701 烧碱 | 14:08候选待许可。午盘保护多未撤，夜盘不可将原双腿当作只有原空 | 14:08减少保护多20，原空20延续。夜盘21:21重新生成候选并保护多20 |
| V2701 PVC | 10月26日10:50候选待许可。原多40仍在，次日回补被仓位挡住 | 当日退出原多40成为空仓，次日10:46获独立许可后以1单位开始第二次研究参与 |

烧碱午盘前像来自已见图；PVC允许承接前夜目标使用前述研究假设。两个试验的时间与仓位属于条件投影。作者未公开可核的许可记录，行为匹配分母保持0。 [烧碱连续图](evidence/SH2701_OCT_CASE.md#同一持仓路径核对午盘收盘和夜盘) · [PVC退出对照](evidence/V_TA_CASE.md#pvc-白天旧多止盈的候选时钟)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-sequence docs/research/lms405/evidence/plan-market-sequence/sh-recover-reprotect.json \
  --output /tmp/lms405-sh-sequence-new.json
```

若需复算测试确认，先用 `jq --slurpfile approvals <同名.fixtures.json> '. + {approvals: $approvals[0]}' <输入文件>` 生成一份含测试记录的输入，再显式增加 `--allow-test-fixture`，并使用新的输出路径。两案均连续复算两次逐字节一致，四次测试许可的作用域逐项核对。无许可与测试许可报告在 `output/lms405-plan-market-sequence-20261127/`。

### 在连续回放中选择恢复原方向的价格条件

新增 `lms405-plan-market-sequence-v3` 的 `RECOVER_ORIGINAL.recovery_price_policy`，也可用单窗口 `lms405-plan-market-request-v2` 显式指定。三条条件都从当前计划和双腿前像均已可知后的完成1分钟K观察价格，要求确认时仍处该轮至少两根连续价外收盘。形态按输入周期，在决策窗口开启、计划和仓位均已可知后才开始。旧输入继续使用其原有计算口径。

| 研究策略 | 额外价格条件 |
|---|---|
| `STARTS_BEYOND` | 允许窗口从区外开始，仍需积累两根严格价外收盘。 |
| `FRESH_IN_SEGMENT` | 当前连续交易段须出现新穿越。 |
| `WITNESSED_SAME_PLAN` | 可沿用本交易日内已观察到的穿越，历史窗口从当前计划与双腿前像均已可知后开始。逐段继承须此前合格价外收盘、重开价仍在区外，并重新累计两根价外收盘。等价或收回使之失效。 |

许可绑定计划修订、条件、仓位前像及本次价格策略。换篇即重新检查，区间数字相同不能自动继承。本研究配置在当前交易日内读取依据。候选失效时钟取确认K结束后一自然分钟加1微秒与请求到期两者较早，休市也照常计时。这里只决定是否给出待许可的撤保护建议，原方向及独立M腿维持既有状态机语义。 [带仓对照与来源](evidence/PORTFOLIO_REPLAY.md#区外重开与同一计划下的破位继承)

- **铁矿I2701，10月27日夜盘。** 从收盘多16空16的假设前像起算，区外起步分支在21:18产生5→1候选。新穿越与同计划继承均没有候选。三条在公开输入下均保留双腿，夜图缺多腿不能判定实账。 [可复算输入](evidence/plan-market-sequence/i2701-night-recovery-policy.json)
- **烧碱SH2701，同一日夜连续条件试验。** 1511–1516仍是旧抵抗代理。显式测试许可下，14:08的候选撤保护多20，原空20贯通。夜盘21:21须有另一份许可才能重新建立保护多20。无许可时两腿维持，下一步缺仓位前提。作者评分分母仍为0。 [原始试验入口](evidence/plan-market-sequence/sh-recover-reprotect.json)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-sequence docs/research/lms405/evidence/plan-market-sequence/i2701-night-recovery-policy.json \
  --output /tmp/lms405-iron-recovery-policy-new.json
```

在同一输入上改 `recovery_price_policy` 可复算另外两条。报告在 `output/lms405-plan-recovery-policy-20261128/`，两品种分别重复计算。烧碱的原v1无许可报告仍逐字节一致。新连续测试覆盖继承、同价换篇失效、信息同刻排除及跨策略许可拒绝。

### 焦煤周末前后的保护许可与仓位延续

JM2609 的6月5日14:06公开帖给出原多保护参考1425–1446。本轮复查作者及合约、价带、日期、持仓与VPLUS等关键词，并查看新浪作者列表。Chrome连接超时，仍未取得6月8日的1446–1464事前原件或带时钟持仓。6月9日作者将4.0.5已锁和5.0前夜止盈分述。两组价带已各自做过行情对照。 [6月5日公开帖](https://www.sina.cn/news/detail/5306449299508533.html) · [6月9日复盘](https://www.sina.cn/news/detail/5307830937850724.html) · [两档候选比较](evidence/PORTFOLIO_REPLAY.md#焦煤保护区迁移与旧区用途)

本试验用 **1425–1446持续适用至6月8日夜盘收盘** 作为显式条件，按最早14:07之后可知，初始多一单位、保护空零。6月5日原帖未明确子版本和该范围是否持续有效。6月9日回述及1446–1464均不进入重放。沿既有规则和先前几何结果使用指定周期。四个窗口只是候选条件试验。

|按自然日的行情窗口（上海时间）|交易日|当前口径首个候选|从此窗口独立许可后的结果|
|---|---|---|---|
|6月5日周五盘中发表后|6月5日|14:52，1→1，收1460，区前|加一单位保护空，后续三个窗口不再给首锁|
|6月5日周五夜盘|6月8日|21:19，1→1，收1473，区前|此前保持未锁时，加一单位保护空，周一继续持有两腿|
|6月8日周一日盘|6月8日|09:45，15→15，收1464，区前|此前保持未锁时，加一单位保护空，夜盘继续持有两腿|
|6月8日周一夜盘|6月9日|21:03，1→1，收1430，区内|只有此前仍未锁且本窗口授权才首次建立保护|

四个窗口都没有许可时，维持一多零空。四份测试许可同时提供时，只接受最早的一份。周五14:52候选的许可若直到下一根分钟可知才到，按过期拒绝；其作用域也无法转用于周一夜盘，夜盘自己的新许可仍可独立使用。周五保护若已按假设成交，连续到周一是**已有保护的仓位延续**，不能计为周一又一次锁定。作者原文无法把该单位投影识别为真实路径。

```sh
case_dir=docs/research/lms405/evidence/plan-market-sequence
case_name=jm2609-june5-june8-protection-carry
jq --slurpfile approvals "$case_dir/$case_name.fixtures.json" \
  '. + {approvals: ($approvals[0] | {"monday-day"})}' \
  "$case_dir/$case_name.json" > /tmp/lms405-jm-june-day-approval.json
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-sequence /tmp/lms405-jm-june-day-approval.json --allow-test-fixture \
  --output /tmp/lms405-jm-june-day-approval-result.json
```

可直接用[无许可输入](evidence/plan-market-sequence/jm2609-june5-june8-protection-carry.json)运行无许可版本；[测试许可](evidence/plan-market-sequence/jm2609-june5-june8-protection-carry.fixtures.json)按窗口独立。两次复算对账一致，验证集合报告SHA256 `e358518a9df41ff36ec5777617c54ca314d7e4fbe0dad6bfdac8f8eb0ae1d83e`。新增作者可评分动作0，原基线保留。

### 抓M部分退出后承接同一个目标

研究序列 `lms405-plan-market-sequence-v2` 可在 `EXIT_COUNTER_M` 的 `DIRECTIONAL_TARGET` 路径显式声明 `inherit_observed_target: true`。只有同一序列先完成获准的部分退出、仍有同一短线仓剩余时，才保存目标已达的分钟。下一步须绑定当时的剩余仓位、同一实月交易日、完整价带和计划修订。若确认前像变动且无法沿用、计划换版或目标K线改变，则停止继承。继承只提供已达目标这项信息，仍要等待剩余仓位可知后全新形成的反向确认及独立许可。全平后丢弃承接信息。`v1`和独立基线继续使用原有口径。

焦煤10月23日研究示例使用10:36报价的条件性前像，假设可见多20手归入同一短线任务。实际MDS行情显示10:38达到1427.5，10:48与10:57分别出现新的5→1反向确认。两份显式测试许可给出20→19→0。只给第一份时剩19手，第二步待确认。无许可时仍为20手。旧序列在第二窗没有新的1427.5触及，只推进第一步。第2次退出量用19手只为检验续接及清空，原版减仓比例、实际动作与账户身份未知。 [带TEST_FIXTURE的输入](evidence/counter-m-target-carry-jm2701.json) · [短线仓证据边界](evidence/COUNTER_M_STUDY.md#焦煤同开均长腿跨越极端m后的管理)

补发图九合约若各自相对焦煤报价相差不超过1分钟，只有14:25相容。10:36仍作为上述工具测试的假设前像，原图的实际拍摄时间与目标前持仓待证。 [九合约报价复查](evidence/COUNTER_M_STUDY.md#焦煤补发图的跨品种报价与晚场换仓)

```bash
dir=$(mktemp -d /tmp/lms405-m-carry.XXXXXX)
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-sequence docs/research/lms405/evidence/counter-m-target-carry-jm2701.json \
  --allow-test-fixture --output "$dir/report.json"
```

公开、部分和完整确认以及旧版比较两次复算一致。CLI定稿 `output/lms405-counter-m-target-carry-20261128/cli-verified.json`，SHA256 `22aba5e4c3bb1e9f410124dac9b0b145b983a3e01a3be7897101f9b53e924ccc`。原烧碱与焦煤计划结果逐字节一致，可评分作者动作0。

验证空向抓M可将上面命令的输入换成[菜油 OI2609 反向空候选](evidence/counter-m-target-carry-oi2609.json)，并使用新输出路径。案例使用6月5日盘后参考区，只读取6月8日行情；13:52接触下沿，13:56及14:45有新的逆向1→1确认。两张测试许可驱动假设短线空2→1→0，无许可为2。作者当日实际持仓及退出均未知。 [菜油与焦煤对照](evidence/COUNTER_M_STUDY.md#菜油空向m在触及远沿后的两次退出候选)

### 焦煤抓M证据与夜盘行情持续回放

同一连续回放可混用外部证据窗口和本地行情窗口。外部窗口声明 `evidence.at` 及 `facts`。每条已知事实须绑定当前合约、动作、仓位前像和请求标识，并以 `RESEARCH_EXTERNAL_EVIDENCE:<计划修订SHA256>:<来源标记>` 或测试用的 `TEST_FIXTURE_EXTERNAL_EVIDENCE:<计划修订SHA256>:<来源标记>` 锁定修订内容。同ID换来源或改计划字段，旧事实与许可无法沿用。确认必须严格早于该步骤固定评估时刻，迟到不能改变它。行情窗口继续自动查完成K并为下一步传入确认后的仓位。

焦煤 JM2701 从10月22日图上空20、保护多20开始。初始条件来自图和价格约束。全换及留旧多13手是既有相容路径，各次日盘动作仍用显式测试证据及许可。两条路径独立验证。

| 路径 | 日盘前后条件投影 | 10月23日夜盘 |
|---|---|---|
| 全换 | 22日22:40清旧双腿，22:59另开M多20，次日15:00结束M多 | 21:06 1m出现1415.5近沿新穿越，21:13严格收于1404.5且确认空向关键K。独立测试许可后，从空仓开启第二次尝试，原方向空20 |
| 部分换 | 22日22:59清旧空20，保留13手旧多、替换7手，独立M多共20，次日15:00退出 | 同一完成行情给出相同空候选，单独许可，重新开空20 |

未提交测试证据及许可时，两案均保持双腿。只提供白天的测试输入时，M退出后保持空仓，夜盘新空等待自身许可。带夜盘许可时两案最终均为原空20、保护与M为零、尝试编号2。夜盘1392远沿未到，研究只验证近沿路径，并保持前案关于21:16与22:05报价候选的区别。部分换仓内部开平顺序、实际作者触发和数量仍未确认，作者动作分母为0。 [焦煤前后图与数量推导](evidence/COUNTER_M_STUDY.md#部分留存旧保护多并检验日盘总仓)

```sh
dir=docs/research/lms405/evidence/plan-market-sequence
jq --slurpfile fixture "$dir/jm-m-then-night-13.fixtures.json" '
  . + {approvals: $fixture[0].approvals}
  | .steps |= map(.id as $id | if has("evidence") then .evidence.facts = $fixture[0].facts[$id] else . end)
' "$dir/jm-m-then-night-13.json" > /tmp/lms405-jm-m-sequence-input-new.json
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py --env-file .env \
  --market-sequence /tmp/lms405-jm-m-sequence-input-new.json --allow-test-fixture \
  --output /tmp/lms405-jm-m-sequence-new.json
```

将13换为0可复算全换路径。两条路径各复算两次逐字节一致，在夜盘开始时截断后，已完成日盘窗口保持一致。无许可及测试报告在 `output/lms405-plan-jm-market-sequence-20261127/`。

### 烧碱从本地行情生成候选

增加 `--env-file .env` 可通过MDS只读加载SH2701的10月27、28日交易日。两日1分钟、5分钟核对冻结指纹，5分钟和15分钟均核对分钟聚合。日盘沿用旧抵抗近沿、5→1及新穿越的既有对照，14:08确认。夜盘用1→1逐个检查到候选可知时的完整Bar，21:21确认时尚无保护带接触。这项早段结果的首次触区和信号存续字段为空，后续触区无需进入此前判断。同一确认分钟已经触区的情形不通过区前分支。

本地行情模式与冻结方式的两套仓位结果、动作及许可记录逐字段一致。许可仍是独立的测试输入，历史版本和实际作者触发仍待证。无参数的原离线结果逐字节一致。实际入口如下。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
  --env-file .env --output /tmp/lms405-sh-plan-driven-market-new.json
```

两次行情模式复算逐字节一致，报告 `output/lms405-plan-driven-sh-20261127/market-verified.json` 的SHA256为 `e7d263ac0690ba2fac929064449e3199685f6d4647eecf058ce65a6d7a916a6e`。LMS定向测试707通过、1跳过，独立复核通过。

### 焦煤跨交易日的部分换腿与新开空仓

用JM2701的10月23日、26日交易日复算原首锁、两张日盘多仓及新交易日今空。选择一组同时可比较全换与部分换的候选时钟，保留140个共同日盘报价三元组。条件起点按22日夜图发布时间后的多20、空20入账。全部结果依赖同账户、完整持仓展示和行情与报价同期等假设，首次图中报价候选只用于条件核验。

| 测试分支 | 22日自然日晚 | 23日自然日及次交易日夜盘 |
|---|---|---|
| 全换 | 22:40清旧空及旧保护多，22:59新开M多20 | 15:00收盘后清M多，21:13确认后才从空仓尝试新空20 |
| 部分换 | 22:59条件投影关闭旧空20，保留旧多1–13作为M方向敞口，同时退出并换入其余7–19手多 | 同样先退出全部M多，再用当晚新计划、独立触发和许可开新空20 |

部分换的复合操作各自要求原仓退出信号、独立M入场条件及当次许可。投影只允许运用等量锁仓且无既有M的前像，令原空和保护归零，保留及换入多合计为独立M。内部开平先后和各批真实成交仍未知。21:13候选下仅22:05为相容夜图报价标签。新空对应第二次研究尝试，上一轮的仓位与许可均不能直接延续。公开输入下所有分支保持原投影。用于成本敏感性比较的换手合计为全换100手次、部分换74–98手次，均从假定初始双腿起算，按每次开或平单腿计数。 [焦煤原始对照](evidence/COUNTER_M_STUDY.md#部分留存旧保护多并检验日盘总仓)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
  --case jm-oct23 --env-file .env --output /tmp/lms405-jm-plan-driven-new.json
```

两次MDS结果逐字节一致，与离线结果除行情来源标记外逐字段相同。报告 `output/lms405-plan-driven-jm-20261127/verified.json` 的SHA256为 `1823b6b0b881fa4bbd09813cbc5b491f92beaea125d0636c1530026ec2a89a9f`。LMS定向测试708通过、1跳过，独立复核通过。作者动作可评分样本仍为0。

### 使用计划、信号与许可文件复算

研究入口支持 `--input` 读取单个实月、单个仓位片段的JSON。计划、信号和许可由输入提供，内核在每个评估时点选择当时可知的有效修订，并核对请求所指的预期仓位和实际回放仓位。触发时间与确认周期由输入引用的证据负责。任一事实不足时保持原仓，报告给出对应状态及未知条件。

| 字段 | 含义 |
|---|---|
| `version`、`cutoff`、`seed` | 版本使用 `lms405-plan-replay-input-v1`。截止为排他时刻。起点包含实月、片段身份、方向、可知时点、原仓、保护、M和尝试序号 |
| `revisions` | 修订包含实月、ID、发布时间、可知时间、来源、允许动作数组和可选到期时间。空动作数组表示暂时无公开动作 |
| `evaluations` | 每项包含评估时点、预期仓位 `before`、动作、数量、计划ID和请求到期，附 `facts` 及可选 `approval`。价格或手数的十进制输入用字符串，时间必须有时区 |
| 输出 | 每步含请求身份、可知的计划和事实、许可及实际前后分腿。当前置事实已齐而许可缺失时，输出 `pending_approval_scope`，供外部确认记录引用 |

可先运行空事实的请求取得 `request_scope`，再将它填入事实的 `case_id`。确认必须明确采用对应的许可作用域、决定时刻和可知时刻。计划变更、仓位变化、请求到期或条件替换都需要重新评估。默认要求实际研究许可的来源记录，带有测试标记的事实或许可只有显式启用测试选项才可使用。文件整体须满足格式要求，各次决策只消费严格早于评估的有效信息。

本地保存两套由烧碱和焦煤已验证报告构建的输入样本，分别是 `output/lms405-plan-input-20261127/sh-input.json` 和 `output/lms405-plan-input-20261127/jm13-input.json`。烧碱走撤多与再保护，焦煤走保留旧多13手并换入7手、退出M和独立开夜空。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
  --input output/lms405-plan-input-20261127/sh-input.json --allow-test-fixture \
  --output /tmp/lms405-sh-file-replay-new.json
```

两案各运行两次，分别逐字节一致，动作、时间、许可、身份及前后仓位逐项与原报告一致。默认烧碱离线结果依然逐字节一致。文件入口的下一项是把已披露价带和完成K候选统一转换为可审查的外部事实，再评估纯行情近似。

### 从已知价带生成待确认文件

`--market-request` 读取一份声明计划的JSON，使用统一MDS加载单个物理合约的完整交易日。输入要求 `version=lms405-plan-market-request-v1`、`seed`、`revision`、`trading_day`、带时区的 `start`、`cutoff`、独立请求有效期 `request_expires_at`、两个十进制字符串组成的 `band`、`operation`、`quantity`、`shape_period`、`confirmation_period`。计划和种子沿用上节结构，实际出处与历史版本由研究输入提供。

支持原向恢复、区内保护及双向区前保护。恢复要求新穿越及确认仍在方向侧，区内保护要求收盘在价带内。区前保护在声明窗口内保留同段接触历史，即使某次接触比计划或仓位更早也不重置；候选自身仍须在计划及仓位可知后形成。这是保守的研究候选口径，作者区间重置条件未知。

报告内嵌通用 `tape`。报告记录确认周期、形态和价格。候选事实绑定这些内容及完整计划修订指纹。复算换掉计划内容或来源时，旧候选事实会被拒绝。输入的截止时刻可改变观测范围，已生成候选的许可作用域还取决于单独给定的请求有效期。待确认标识产生后，许可方须以对应作用域创建独立记录，并将下一次评估放在许可可知之后、计划和请求到期之前。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
  --market-request output/lms405-market-request-20261127/recover-request.json \
  --env-file .env --output /tmp/lms405-market-request-new.json
```

烧碱日盘14:08恢复、夜盘21:21提前保护分别用对应计划和条件前像复算。夜盘前像假设日盘撤腿已发生。两次均仅等待当次许可，数量保持各自起点。两组各复算两次逐字节一致。报告在 `output/lms405-market-request-20261127/`，日盘与夜盘SHA256分别为 `d2a262f6e598d54d6113193522c1fd197bf84f97b4bc8c46653fc6a25f777984` 和 `490008d4d221429f11f8f30fee4788d2eb0ce74b10db62bf7ab1b3a03d3b5f07`。LMS定向测试710通过、1跳过。

### 原多仓的区前空向保护

菜油6月3日的作者记录明确提出高波动时可在10175–10197之前或区内寻找空向V+，可降低到15分钟。焦煤6月9日复盘也描述了原多仓在1446–1464之前或区内保护，事前VPLUS原件仍缺。研究入口支持区前保护显式选择1→1、5→1或15→15，采用同一价带几何的镜像口径。原多找空向确认时，收盘须在保护带上方，且确认时已完成的同段分钟尚未触区。跳至带下方不提供提前保护候选。周期搭配属于研究配置，作者的具体确认K周期和V+公式未披露。 [菜油归档](../lms-source-archive/03-单品种分析/2026-06-03/菜油/S5305666088472874.md) · [焦煤复盘](https://www.sina.cn/news/detail/5307830937850724.html)

新增的原多分支及15→15分支，和连续序列采用同一许可时限。下一根1分钟Bar可知、计划到期或请求退出窗口，任一先到即停止接受该提案。分钟内触区与许可的先后仍未知。测试许可按期只增加指定保护腿，原方向、原腿数量和尝试编号延续。已有烧碱原空的独立1→1保护和恢复报告复算逐字节相同。

|实月和窗口|价带和周期|本地MDS结果|
|---|---|---|
|OI2609，6月3日，10:14可知后至收盘|10175–10197，15→15|第一根接触带的完整分钟10:31结束。15→15及1→1的补充诊断在可用窗口均无合格区前确认。|
|RU2701，10月14日交易日|20765–20905，1→1|全日最高20455，开盘已在低于价带的远侧。没有区前候选，也没有区内接触。正文仅说明下一次保护参考，系统版本未知。 [橡胶原文](https://www.sina.cn/news/detail/5353606200165081.html)|

两份输入采用原多一单位的研究前像，当前文章按发帖显示分钟结束作可知代理。未将账户、真实持仓或具体成交补入。两例原多保持一单位，保护仓均为零。可评分作者动作0。

```sh
d=$(mktemp -d /tmp/lms405-original-long.XXXXXX)
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research
for sym in oi2609 ru2701; do
  services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
    --market-request "docs/research/lms405/evidence/$sym-before-band-protection-request.json" \
    --env-file .env --output "$d/$sym.json"
done
```

两份报告重复复算一致。结果见 `output/lms405-original-long-protection-20261128/`，OI2609与RU2701的SHA256分别为 `c333c4f7911aa873c4049b0fd3b12af475decd15e70d94f114e9c94b0f9ec480` 和 `fd84bea1bfcc38d5c97e6a6287bafaa41fe33fbe1c26bc993628872c9bc68d6a`。

### 5分钟形态与1分钟确认的区前许可

在 `PROTECT_EARLY` 中显式请求5分钟形态与1分钟确认。形态须起于声明计划和条件持仓均已可知之后。确认分钟也参与触区检查，确认前或本分钟已触区时，不提出区前保护。候选可用后等待与计划、实月和持仓前像绑定的独立许可，最迟在下一根1分钟K可知时到期。以下两个案例均使用单位持仓前像，保守采用发帖显示分钟结束作为计划可知代理；历史编辑、账户及真实动作待证。

| 实月、保护带及方向 | 1→1首个确认 | 5→1首个确认 | 15→15首个确认 |
|---|---|---|---|
| 豆一A2605，4795–4803之上，原多加空 | 4月10日09:36，收4840 | 4月9日21:48，收4876 | 无 |
| 烧碱SH2701，1595–1603之前，原空加多 | 10月23日21:45，收1566 | 10月23日21:16，收1568 | 10月23日22:00，收1573 |

时刻为2026年北京时间。豆一正文提出向区前推进，子版本、实际距离上限和执行事实未知。烧碱19:07正文明确4.0.5持续交易该品种，19:28的VPLUS给出保护带和区前寻找反向V+的条件。夜图开均能容纳5→1确认以后的价格，账户连续性和实际确认仍未知。两份5→1报告分别复算三次一致。无许可时原仓一单位、保护零；匹配的测试许可只增加一单位保护，交换许可作用域会拒绝。 [豆一原文](https://www.sina.cn/news/detail/5285902597230444.html) · [烧碱计划和夜图价格约束](evidence/SH2701_OCT_CASE.md#把23日夜盘保护区接入九品种回放)

焦煤JM2509的反例来自2025年7月22日的5分钟ibar锁定说明及16手保护空图。按截图均价与价格边界，即使把确认可知时点相交的下一分钟划进后窗，仍至少2手需要早于09:12的1分钟严格收破确认。仅取严格晚于确认的完整分钟时，至少5手在该后窗之外，其中可能包含被排除的相交分钟。5→1完成K候选因此无法单独解释整腿。09:11盘中破位已可能容纳该均价，交易先后、是否分批和当次4.0.5子版本仍不可判定。两份可运行案例均为已见开发材料，作者动作评分分母为0。 [焦煤图与逐手边界](evidence/SIGNAL_CHAIN_JULY22.md#7-保护空腿的开仓均价约束)

```sh
d=$(mktemp -d /tmp/lms405-early-5to1.XXXXXX)
export PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research
for sym in a2605 sh2701-oct23; do
  services/quant-api/.venv/bin/python scripts/research/lms405_plan_driven_replay.py \
    --market-request "docs/research/lms405/evidence/$sym-before-band-protection-request.json" \
    --env-file .env --output "$d/$sym.json"
done
```

复算报告和三周期对照位于 `output/lms405-early-5to1-20261128/`。豆一、烧碱和对照报告的SHA256分别为 `eb269e5b7982040c5bc6421d5bd3c3ef5a913def24f386bdbddbf8561a1ffe59`、`3b0ce16e5eb1ad2fd5d58fd9c6a5f2ef5bd340d3722d63bc4357fa74ac5f21ef` 与 `d77537e4369d3d21377982adfd24b840ff2219bc31285797300f5c3fa36237c5`。

### 菜油两档保护的计划重放

同一份6月3日盘中建议分别声明近档与远档，以原多一单位为条件前像。当前可见正文从10:14作保守可知代理，原文历史修订及作者实际选档待证。把1→1和15→15与近远两档、区前和区内两条路线交叉，得到八个独立请求。自然日与交易日、该段首次接触与当前信号分别核对。 [6月3日作者建议归档](../lms-source-archive/03-单品种分析/2026-06-03/菜油/S5305666088472874.md)

|请求|可用候选（北京时间）|解释|
|---|---|---|
|近档10175–10197，区内1→1|10:33确认收10177|10:31该段首次触及近档，确认收盘在带内。|
|远档10019–10151，区前1→1|同一根10:33确认，收10177|确认高于远档上沿26点，该段此前无远档接触。把区前操作用于常规远档属于研究对照；作者没有公布「附近」的定量范围。|
|其余六个请求|无候选|两档15→15均无区前或区内确认。近档1→1无区前，远档1→1无区内。|

只给计划和行情时，两条候选均待独立许可，仓位保持一多零空。分别给定精确匹配的 `TEST_FIXTURE` 许可，两种情景各自投影为一多一空；交换许可，两边均因作用域不符而拒绝。两条替代情景分别从同一前像开始。6月4日作者暂锁披露给的是10273–10315，日期及价带均不同，不能给6月3日的任何候选赋实际锁定标签。焦煤4月23日虽有4.0.5锁定自述及两个保护参考，事前计划、生效时点及成交仍未取得。 [6月4日暂锁](https://www.sina.cn/news/detail/5306128623993006.html) · [焦煤4月23日复盘](https://www.sina.cn/news/detail/5290900347693045.html)

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_protection_band_choice.py \
  --compile-oil --env-file .env --output /tmp/lms405-oil-band-approval-new.json
```

两次复算逐字节一致，合格作者动作0。结果保存在 `output/lms405-oil-band-approval-20261128/report.json`，SHA256 `cc55a1a1b2eb0406dd1a8c971aeafaece52edc71db2429d1b4fdea84bd350506`。

## 菜油、纯碱与PTA的计划准入

[三案准入对照](evidence/PORTFOLIO_REPLAY.md#菜油纯碱与pta的计划准入对照)复算仓位用途、跨交易日可见腿及公开价带暂停三类缺口。首个候选留出窗口预留为11月16日至20日交易日，待规则固定后再读取验证材料。焦煤、烧碱、玻璃、铁矿、PVC与橡胶的已见对照仍归开发证据。

## 橡胶转强、站稳与恢复

[橡胶五个交易日对照](evidence/PORTFOLIO_RECONSTRUCTION.md#橡胶转强站稳与恢复的五日对照)在同一实月合约核对分水岭、强侧目标、原空恢复参考和反向M区。分水岭外持续收盘可与反复回带同日发生，目标远沿兑现也未确定撤保护的许可。原向恢复继续要求计划明示对应用途，并以新的同向确认证据独立检查。

## 铁矿与PVC的撤保护判别

[铁矿与PVC撤保护对照](evidence/PORTFOLIO_REPLAY.md#铁矿与pvc撤保护的条件对照)复算31个铁矿报价标签和PVC三个近沿候选。铁矿在同账户完整表的假设下支持撤保护、保留原空，快慢及近沿许可仍有多解。PVC排除了将近沿价动与近似确认直接当成解锁许可的候选。后续同一研究入口应以当前仓位、计划用途、严格可知的触发和当次许可逐步判定。

## 玻璃退出、保护与回补反例

[玻璃动作判别](evidence/FG_SA_PAIR_CASE.md#玻璃止盈撤保护与重新参与的判别)将明确止盈自述、买平回报和待回补分开核对。9月案例缺退出后的数量，10月回报缺版本和账户关联。新补的10月28日复盘及行情排除了“旧多向近似信号加首次触近沿就进极端M”的候选组合。计划驱动回放须按原仓、反向保护腿和退出后仓位分别绑定许可。

## 九品种组合与连续分腿核验

[组合复算入口](evidence/PORTFOLIO_REPLAY.md#在九品种入口复算烧碱和焦煤的连续分腿)可同时输出九品种独立回放和烧碱、焦煤的条件路径。烧碱检验“留原空、撤旧保护、夜盘重新保护”，焦煤检验“退原空、全量或部分更换多腿、夜盘独立新空”。报告保留截图字段、交易日、各路径的许可与报价候选。截图起点、待证许可和账户连续性均为条件，作者动作可评分样本仍为空。

## 2026-11-27 烧碱和焦煤的原仓与保护腿跨图对照

[P0连续持仓回放](evidence/SH2701_OCT_CASE.md#同一持仓路径核对午盘收盘和夜盘)核对烧碱午盘双持、收盘只列原空和夜盘全今新多。四条独立许可路径与三图价格相容。提前保护在11个严格夜间报价候选相容，等首次触区在10个相容。烧碱在冻结早期价窗及相同账户假设下支持原空继续留存；焦煤的旧空退出后仍可留部分旧多，次夜空腿须独立新开。共同可复用的是分腿追踪，作者触发时点仍待证。

## 2026-11-26 焦煤旧保护多部分留存

[部分换仓与日盘总仓对照](evidence/COUNTER_M_STUDY.md#部分留存旧保护多并检验日盘总仓)用同一轨迹支持保留1–13手旧多、另换入7–19手的解释。两张日盘原图的逐行总仓等于显示合计。若两图为同账户完整展示，继续持有旧空20手不相容；先独立退原空、留下部分旧多继续承担方向敞口仍有价格解。全量换仓与部分换仓仍无法用现有均价区分。

## 2026-11-26 焦煤首锁后的全量换腿与新空时点

[同一轨迹对照](evidence/COUNTER_M_STUDY.md#同一轨迹检验焦煤原仓退出和次夜新空)从首锁重放接上原仓整组清理、另开并退出短线多、建立全新空。36条试验中12条同时容纳首图、23日收盘及至少一个夜盘报价。能同时容纳21:16和22:05的四条路径依赖15:00收盘后退出短线多及21:01纯价格开空；若21:01才退短线多，21:13形态只容纳22:05夜图。作者退出时点、空头VPLUS和部分换手仍待证。

## 2026-11-26 焦煤首锁接入九品种重放

[九品种同窗与焦煤跨图检验](evidence/PORTFOLIO_REPLAY.md#焦煤首锁接入九品种并核对收盘接续)只变更焦煤。22日夜图原空和保护多在五个报价候选下均相容，组合逐图侧别从26/70增至29/70，同合约双腿从2/15增至3/15。第三条新增相容是23日收盘多仓，前后开均联合检查要求至少换过7手，模型却完整留存。23日夜图还要求一条今空，模型保留的是旧空。首锁有可复算近似，换腿和重新入场仍待还原。

## 2026-11-26 两晚共同保护门槛的九品种重放

[九品种实跑对照](evidence/PORTFOLIO_REPLAY.md#把两晚的共同门槛接入九品种重放)从10月19日交易日空仓复算。各品种按自身条件的控制为26/70条可见腿价格相容、2/15组同合约双腿相容。两晚分别加较早及较晚的共同保护门槛后，结果为25/70与1/15、22/70与0/15。变化可追到橡胶、玻璃和烧碱被拦截的保护提案。两套固定时点假设均未改善现有对照，控制仍按各品种自身条件运行。

## 2026-11-26 保护条件跨日期复核

[10月22日六腿共同窗口](evidence/PORTFOLIO_EXPOSURE_STUDY.md#把27日的放行条件带回22日六条多腿)沿用27日的近似形态口径，只用22日各品种自己的价带。六条报价唯一共同候选为22:08。严格剔除报价分钟时烧碱整腿无价格解。允许整根报价分钟时，至少2手烧碱要用该分钟的价格，玻璃则把六腿共同放行的价格时限压到21:08之前。焦煤21:45及橡胶21:04的各自候选有整腿价格解，玻璃21:12之后仍至少缺7手早价。

## 2026-11-26 同图三品种的新多时间窗口

[菜油、橡胶与烧碱的独立条件](evidence/PORTFOLIO_EXPOSURE_STUDY.md#三条新多的独立时点与共同放行)用各自行报价核对整腿开均。橡胶21:15确认属于形态触保护区后收在区外，烧碱21:21属于区前，菜油21:16只有分水岭前的几何。无共同报价分钟，最小行标签跨度2分钟。假设三品种在21:21或21:29共同放行仍有价格解，等到菜油22:07触及分水岭才统一放行则无三腿解。

## 2026-11-26 菜油新多的保护与短线条件

[菜油防守与弱转强对照](evidence/PORTFOLIO_RECONSTRUCTION.md#次夜多腿的防守与独立短线对照)复核9月两个角色来源和10月候选报价。10月的21:16、21:36都是夜盘多向候选，在两个报价候选下均能容纳整腿开均。10月28日交易日最高10281，达不到以分水岭上沿10283作标尺的弱转强候选。22:10报价情景还排除22:08第一次收进分水岭就全撤多且未再开多的路径。10月实际保护区和独立试多许可仍未披露。

## 2026-11-26 菜油同秒报单与后来双持

[菜油同秒报单到后续双腿](evidence/PORTFOLIO_RECONSTRUCTION.md#同秒报单分钟的空腿能留下多少)把同一批保留空手的开仓价同时放进首图和日收两次均价。按同账户、完整同步持仓及交易日条件，后来双持的旧空40中，0–4手可取报单分钟价格，至少27手需用该分钟之后的价格。若等21:59首次收破分水岭上沿再开，首图至少36手缺早价。两个报单仍无法从截图确认先后、数量或策略归属。

## 2026-11-26 PVC夜盘卖平后的仓位构成

[PVC卖平与同夜新多](evidence/V_TA_CASE.md#pvc卖平与同夜新多的先后约束)将21:09:59卖平与夜图今多40、开均5117逐一对照。按回报日期为26日晚的情景，16个单行报价候选中13个容纳卖平后全新取价。若再等21:25的1分钟多向候选，整腿相容减至11个。旧计划当日已披露止盈。新计划左多和空向参考带在本窗口未触，右多5195未突破。卖平减少多仓，原多与保护多的角色仍须账户与另一腿来判别。

## 2026-11-26 日盘原仓退出与撤保护

[玻璃、烧碱与铁矿的同表对照](evidence/FG_SA_PAIR_CASE.md#同表三品种的原仓退出与撤保护)用10月27日相同的午盘和收盘表检验动作角色。只有假设同账户、完整展示且仓位与报价同步时，玻璃才可从空20推到收盘空仓，烧碱由双20转为保留原空20，铁矿两腿各16仍见。玻璃14:08买平提供减空证据，无法关联同表数量或当次系统。即使把信号可用窗口放宽到14:08内的未知秒数，M上沿844的首次连续两收仍到14:10，四组近似关键K也均未在回报分钟结束前确认。

## 2026-11-26 焦煤夜空到午盘多仓

[23:00与次晨两张中间持仓表](evidence/COUNTER_M_STUDY.md#两张中间持仓表对焦煤换腿的约束)补入焦煤链。23:00七行合计176手，缺焦煤两腿。若与首夜和午盘为同账户完整持仓且报价同步，原空20最晚在23:00前已移出，午图多20须随后形成。早图10:13没有共同报价锚。按发帖分钟结束后才开始的更严格试验，10:49的1→1及11:15的15→15都要等11:28结束的分钟才有整腿价格解，两条至少10手须使用该分钟的价格范围。

[焦煤26日夜空到27日午盘多仓](evidence/COUNTER_M_STUDY.md#焦煤26日夜空到27日午盘多仓)核对同一实月的今仓与精确开均。夜图今空20、开均1372.00排除直接沿用上一交易日旧空。在21:05的1分钟空向候选后，23个单行报价候选中20个可容纳整腿开均。若把入场前已过的目标计入新仓退出，21:15反向候选会在17个报价候选前清掉该腿。27日午图多20、开均1385.25，同时容纳先平空再开多与先加多保空的模拟路径。11:29回分水岭的完成Bar晚于严格午盘报价切点，空腿是否保留需另证。

## 2026-11-25 九品种组合逆向

[焦煤首图接续到日盘与夜盘](evidence/COUNTER_M_STUDY.md#由已重放首锁约束旧多留存与新空)把旧多价格限定在22日21:45保护候选后，并排除前后报价分钟。23日收盘多20、开均1415.03最多保留旧多13手，至少7手须替换。夜图今空20是新交易日的仓位；若用21:13确认，21:16报价至少缺2手早价，22:05允许整腿。旧仓清理、抓M、退出M及另开空在试验中分别授权。

[焦煤首图原空与保护多的组合对照](evidence/PORTFOLIO_REPLAY.md#焦煤首图原空和保护多的缺口分解)确认模型先在19日清掉能容纳1410.50的原空，又以22日日盘旧多错配夜图今仓。暂缓原空清仓并加入22日21:45的15→15区内保护候选后，首图五个报价候选双腿均相容。仅留原空或仅加入15分钟分别得到1/2与0/2。21日分水岭另起空的试验被固定风险边界退出。

[铁矿原空接入九品种实跑](evidence/PORTFOLIO_REPLAY.md#九品种同一起点的合并重放)从10月19日交易日空仓重新计算所有实月。保留铁矿原空后，单腿分别从15/70升至24/70、从17/70升至26/70，同合约双腿均为2/15。每张图各自要求同一报价分钟标签，累计最多为23/70、25/70。九条改善均来自同一铁矿空腿跨图留存，实际保护许可和共享组合风控仍未取得。

[铁矿27日午盘保护的手数与取价](evidence/I2701_OCT_CASE.md#午图今多的三段手数和低价约束)固定同一模拟原空，并复核午图今多16、开均663.34。夜盘及按10:14分开的两个日盘窗口各自均可容纳整腿，153种三阶段手数组合均有价格解。至少9手须用低于667的价格，至少5手低于664.5。若等当日日盘11:29首触667才建，即使把首触和报价分钟全纳入也至少需5手更早价格。今仓排除22日旧多直接留存，早图缺列不定位新腿。

[铁矿首图多16手的报价与保护窗口](evidence/I2701_OCT_CASE.md#22日首图的保护多腿与报价跨度)将已留存的模拟原空固定。单行21:01的候选至少2手低于开盘价；开盘已有许可的试验有解，等首根分钟收盘已太晚。固定该行后，八行图的相容分钟结束标签至少相差67分钟，后三个候选仅需3、1、1分钟。后三个晚窗均可容纳667回收后形成整腿；等盘中穿过671才一次补全的路径不相容。22日保护原句的量级冲突与作者信号仍待证。

[铁矿682.50原空的清仓依据](evidence/I2701_OCT_CASE.md#68250原空一直留存的条件对照)在不改模拟风险边界的情况下，将缺独立依据的局部反转清仓标为待核。19日起算的同一模拟原空从22日首图到27日夜图匹配9条空腿字段，原先为0；23日起算仍0。三组双腿尚无同一报价相容。分水岭上沿试验与单纯等待独立证据产生同样路径，作者实际止盈或保留公式仍待证。

[烧碱22日形态失效后的补足条件](evidence/SH2701_OCT_CASE.md#形态失效后如何解释余下保护手数)固定21:48破低，比较原保护任务延续、回收1610、回收旧形态高点1613和重新形成关键K。22:06单收过1613在严格窗口可容纳开均，但报价分钟至少要承担8手。等22:07第二根收过，高点分支仅在准许使用相交分钟时相容。1610两种回收与任务延续产生相同手数分配，原版选择仍待证。

[烧碱22日首笔保护的盘中穿越对照](evidence/SH2701_OCT_CASE.md#22日首笔保护的盘中穿越和失效)找到21:20完成的5分钟内包及下一分钟对1613的盘中穿越。若仅把它当作更早的观察时钟，后续价格能容纳20手开均1618.5，但至少5手须用21:48形态低点失效以后的价格，其中约束还要求至少2手使用22:08报价候选分钟。玻璃即使允许盘中穿越也至少缺7手更早价格；纯碱、焦煤和铁矿在该5分钟形态口径没有候选。现有六品种对照支持继续核查分批保护与后续独立许可。

[烧碱23日夜及27日早盘的保护连续重放](evidence/SH2701_OCT_CASE.md#连续重放23日夜和27日早盘的保护腿)在同一原空上加入23日21:16加多及22:27撤多。共同19日起点、27日早盘保持待重评时，组合单腿达15/70；假设完成后回收1483–1485可加多，并使用早图复读今仓，则达17/70，双腿均2/15。20日单合约的最后一条路径达到13/14单腿、4/5双腿，仍缺22日首图的保护多。区域回收保留为本案假设。

[烧碱早期原空及后续撤换](evidence/SH2701_OCT_CASE.md#从早期候选入场接上27日保护撤换)检验09:18区内关键K和09:31首次收破两条入口。19日起点仍有模拟多仓，两条都被挡。20日起点假定从空仓开始，两个入口加14:34撤多、21:29再加都达到烧碱10/14单腿和1/5双腿相容。共同19日起点只增加烧碱夜图多腿，总计14/70、双腿仍2/15。23日晚和27日早盘的中间保护腿仍缺形成与撤换依据。

[橡胶旧保护撤换与新保护](evidence/PORTFOLIO_REPLAY.md#橡胶原空留存及两版保护区撤换)复算两种撤多时钟并保留同一模拟原空。两条均在27日21:15后按新带再加多，对18个单行报价中的16个新增双腿相容。19日起点组合达到13/70单腿及2/15双腿，23日起点为10/70和1/15。26日完整表条件对照倾向21:01较早撤多；无账户和报价同步证明，暂不选定原版时钟。

[盘整目标后清原仓的九品种对照](evidence/PORTFOLIO_REPLAY.md#盘整目标后的反向关键k是否足以清原仓)把仅有盘整目标及反向关键K的清仓留待独立确认，保留原有风险和环境反转退出。19日起算单腿由7增至12条，23日起算由5增至9条，双腿仍分别为1和0。改善集中在橡胶；铁矿原空退出推迟但仍早于首图，烧碱入场价依旧不合。优先用橡胶已给出的两版保护区和多腿今仓核对撤换。

[铁矿和烧碱原空的入场与留存核对](evidence/PORTFOLIO_REPLAY.md#铁矿和烧碱原空的入场与留存分别核对)发现铁矿两次模拟原空在清仓前已有能容纳682.50的价格，都在首图前被退出。烧碱现有入场在原交易日最高不超过1718，单改持有也无法解释1720.0。研究优先保持原方向腿、保护腿与试单的退出条件独立，并针对烧碱区分早先已有原空与区内先试错。

[九品种原仓起点对照](evidence/PORTFOLIO_REPLAY.md#将九品种空仓起点前移后的原仓核对)固定规则，将空仓起点从23日交易日前移至19日或16日。70条单腿相容由5增至7，15组双腿由0增至1。玻璃23日15:00收盘图即使排除报价分钟也两腿相容，22日夜图仍不吻合。34条有报价锚的全昨仓记录均有较早单日可容纳手数和开均，但只有4条符合严格回放。优先查烧碱1720和铁矿682.50两条重复原空在19–21日的事前计划及持续持仓条件。

[玻璃分批保护所需低价手数](evidence/FG_SA_PAIR_CASE.md#玻璃分批假设需要的低价手数)复核19个单行报价候选。首批若只有7手，至少6手要用826，其余首批也须在826–827。若826无法在许可后使用，首批至少10手。现有回报图只有相邻系统的聚丙烯记录，玻璃分钟内的信号与成交仍未知。

[玻璃和焦煤分批保护的许可时限](evidence/FG_SA_PAIR_CASE.md#两阶段保护的许可分钟敏感性)预设首批量0、5、10、15、20手，再核价。玻璃授权后的整分钟只能容纳首批整腿。分批方案要用到与21:01首触许可相交的下一根分钟，该分钟最低826。焦煤用同样口径仍可等21:45才形成整腿。两案较早阶段都缺独立已知形态与动作许可。

[不同品种的保护等待时限](evidence/PORTFOLIO_REPLAY.md#同一保护时钟在八个持仓窗口的核对)把九品种相同的保护时钟运行在八个旧空前像窗口。剔除报价分钟后，立即版和等触区版分别在15和13个候选时点容纳完整多腿。橡胶22日21:37至少2手须使用严格触区后窗口之外的价格，允许整个触区分钟则仍可容纳全部手数。玻璃19个报价时点都至少要比现有21:12触发早取得7手价格，指向更早或分阶段保护。

[组合比较提前保护立即触发与等触区触发](evidence/PORTFOLIO_REPLAY.md#提前保护等首次触区的九品种对照)将同段信号存续接入可选九品种回放。等触区版把唯一的烧碱模拟保护从23日夜图对应的21:16换到27日夜盘21:29。前版和新版分别解释一张烧碱夜图的多腿，组合总数均为5/70单腿相容、0/15双腿相容。早盘新多腿以及1720原空的开均仍未重建。

[烧碱旧保护信号是否存续到次晨](evidence/SH2701_OCT_CASE.md#夜盘旧保护候选的存续检验)复算26日21:16的一分钟内包确认。21:18回到突破边界，21:44收破完整形态且有新空向确认，两者都早于公开改判时点。跨夜延期已无法解释早图新多腿。27日夜盘烧碱和22日夜盘橡胶的部分候选则能在同一交易段等到触区。

[烧碱跨交易日的撤保护与再保护检验](evidence/SH2701_OCT_CASE.md#另一条连续持仓对现有撤保护规则的检验)把冻结条件用于23日夜图至27日早图。允许旧带区前信号会在26日10:42过早重锁。要求新区保护的路径符合两张中间表的条件空向状态，但未生成早图今多20手。在23:00报价锚之后，到次日09:22为止的完整分钟已足以容纳开均1490.1。当前缺改判后有效保护区、盘中信号或独立许可，未将目标区代作保护区。

[左侧触区的跨品种检验](evidence/RIGHT_SIDE_STUDY.md#左侧触区的跨品种检验)复算PVC、玻璃、焦煤与纯碱。PVC有明确左多参考。玻璃有明确左空参考，后续首个交易日未触该区和共享的破位压制区。焦煤形态触区、确认收在区外的样本只能用于盘后对照。纯碱951–957为分水岭，等首次接触完成后再从零形成整腿的价格解释被排除。九品种近似仍只在PVC的特定价区使用左侧条件。

[PVC左多价区与开均对照](evidence/V_TA_CASE.md#左多形态触区和确认收盘)在同一九品种回放中比较形态触区与确认收在区内。10:50形态5059–5067在5045–5074内，确认收5076。前一口径保留午、收、夜三条PVC多腿相容，后一口径失去三条。更早的三个分钟候选若假定完整留仓，同样可容纳三图开均。

[PVC右侧参与接入九品种候选](evidence/RIGHT_SIDE_STUDY.md#右侧参与接入九品种回放)只对两条可明确定位的PVC右侧分支启用。26日21:55的旧模拟新空被挡下。27日22:12的独立右多候选遇到模型已有多腿，滚动路径保持持仓。九品种逐腿、逐报价结果与上一版相同，仍为5/70单腿相容和0/15双腿相容。

[首次收破与试错许可跨品种对照](evidence/RIGHT_SIDE_STUDY.md#首次收破与试错许可的七窗对照)复算烧碱、PVC、橡胶和焦煤七个窗口。PVC右多22:07首次收过5195，22:12才有本轮新关键K近似；PVC右空虽走完价格回试，缺后续空向确认。焦煤明确放弃的历史场景也有下破及顺向形态。首次收破保留作观察时钟，新增敞口仍依赖当次计划、空间和独立信号。

[烧碱1720原空的入场与留存](evidence/SH2701_OCT_CASE.md#1720原空的入场时限和五个起算窗)把独立回放前移至16日交易日。19日分水岭计划之后，20日09:31是能容纳整腿开均1720的价格候选。最早符合分水岭下方的关键K近似为11:03，若只从首次收破后起算，至少5手要用更早价格。五个起算窗均未同时解释22、23日图中的两腿。

[烧碱区前保护和九品种对照](evidence/SH2701_OCT_CASE.md#把23日夜盘保护区接入九品种回放)把归档价带与独立关键K候选接入从空仓起算的回放。烧碱23日21:16的5→1候选在1595–1603之前，并能解释四个报价候选下的新保护多腿开均。九品种侧别相容恢复至5/70，双腿仍为0/15。烧碱原空在样本开始前已有持仓证据，研究候选的开仓价仍不相容。

[九品种分任务持仓与统一验收](evidence/PORTFOLIO_REPLAY.md#分任务仓位与从空仓起算的统一验收)将分批保护、恢复原向、独立抓M及趋势腿退出接入同一仓位规则。新对照从空仓逐根计算，保留试验性方向开退、要求独立保护许可。70条截图侧别相容4条，旧管理版5条，两版15组双腿相容均为0。差在烧碱一条多腿，当前需要识别可以事前使用的保护价区和反向触发。

[九品种持仓角色条件重放](evidence/PORTFOLIO_REPLAY.md#纯碱提前保护与菜油双腿用途)补齐纯碱和菜油两案。纯碱首根完成分钟后的价格可容纳保护多腿，触区本身未改变研究仓位。菜油两种假设都可从多空各40手变为只留空40手，恢复原空与退出抓M分别需要自己的许可。九品种均已纳入条件研究时间轴，作者动作评分样本仍为零。

[PVC止盈、方向腿更换与未解锁对照](evidence/V_TA_CASE.md#pvc止盈减仓与重新参与的组合回放)统一了阶段身份。五张卖平回报图保留为一条公开观测。旧40手到午盘仍为40手的情景，10:46和10:50确认后才新开分别至少换18和22手；整腿清掉再回补仍有价格解。4月不同实月的未解锁反例不回填到10月路径。

[铁矿撤保护与夜图展示范围](evidence/I2701_OCT_CASE.md#铁矿夜图范围和撤保护回放)核对夜图表尾10行246手，逐行相加无缺口。仅按可见空腿，保留与撤保护均相容。再假定两图同账户、完整且与报价同期，快确认撤保护在31个报价分钟开始前均相容，慢确认与近沿各30个。撤后发帖前严格后段最高663.0，无法把整条多腿重建为原开均663.34，四种多向近似也均无新候选。

[九品种生命周期研究时间轴](evidence/PORTFOLIO_REPLAY.md#九品种生命周期研究时间轴)将已归档观察、公开计划与独立的模拟仓位片段按可知时间串联。统一验证分批保护、单腿撤换和暂停后回补的许可时钟。14次公开输入尝试均未改仓，17次测试尝试中7次按各自许可推进，108次前缀续接一致。

[PTA暂停与恢复计划的研究回放](evidence/V_TA_CASE.md#pta的公开价带暂停与重新发布回放)把六次暂停披露接入时序检查。缺新价带阻断依赖该价带的新开和回补，旧仓保护、退出及独立开仓须分别有信号和许可。对照夜盘与早盘原图，34手中至少19手留存在同账户假设下相容。恢复只跑了测试场景，历史实际复模仍未知。

[菜油与橡胶同图的独立和共用时钟](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油和橡胶同图新多的时限)核实两行仅在22:07、22:10共同报价相容。若每品种的新多均在同一个可知时点之后形成，共用时点须分别早于22:01、22:04。分别等各自近似信号和共用21:16时点均有价格解，统一等到菜油首次触分水岭的分钟完成则无整腿价格解。菜油分水岭的角色仍是盘整参考，橡胶保护搜索区也未约束实际成交价。

[纯碱与烧碱的反向信号时限](evidence/PORTFOLIO_REPLAY.md#从首夜开均倒推反向信号的最晚可知时点)复算了同屏22:08边界。若纯碱20手全部来自同一个信号可知后的完整分钟，信号须在21:11前可知。烧碱剔除报价分钟后全窗不相容，至少2手需要使用报价分钟价格；完整纳入该分钟时，反向信号的条件时限为22:07前。两条线索都指向要查分钟内的反向信号，作者实际许可仍未取得。

[九品种的保护、补足与撤腿对照](evidence/PORTFOLIO_REPLAY.md#同屏两段保护与独立撤腿对照)将同屏六行的共同报价边界收窄到22:08。玻璃与焦煤有238组相容首批手数组合；两条整腿在各自确认后才保护也能达到模拟等量，但玻璃的开均排除该路径。其余七品种分别记录缺价带、缺相应形态或同图无仓位行。烧碱另日的撤旧再加及PVC未解锁作为独立对照，不连接成同一账户仓位。

[提前保护与确认后补足的许可](evidence/FG_SA_PAIR_CASE.md#提前保护与确认后补足的许可)把作者的前推价带、降周期、找反向信号和组合局部锁定分别核对。两层模拟许可独立。玻璃回看的首批相容手数7–20，焦煤0–16；无证据把任一数字写成作者仓位公式。只有触区不会改仓，已有模拟部分保护但缺后续许可时不补足。

[同屏玻璃和焦煤的三段保护手数](evidence/FG_SA_PAIR_CASE.md#同屏玻璃和焦煤的三段保护手数)把首次触区前、触区至关键K确认、确认后的手数放入同一开均约束。玻璃最早21:12明确满足区内与形态触区条件，但19个报价端点均至少需要7手较早价格，整腿可在21:01触区后分段形成。焦煤快周期无候选，加入15→15后21:45出现区内候选，5个报价端点均容纳整腿。两行的共同报价边界22:08、22:09结果一致，仍无法给实际持仓图定时。

[橡胶的再保护迁移检验](evidence/PORTFOLIO_RECONSTRUCTION.md#橡胶对区前再保护条件的检验)固定烧碱候选。23日旧计划下的区内再保护有7个数量与开均相容边界，无需新计划，未构成旧带区前再保护反例。27日有新计划但原候选漏保护，形态K触区后允许确认收在区外时有21个相容边界。新分支在两组烧碱上没有改变动作，仍待更多反例。

[烧碱两天的再保护对照](evidence/SH2701_OCT_CASE.md#两次恢复后的再保护条件)比较十种研究路径。仅「恢复后有新发布保护带才开放区前候选，同用1→1和5→1」兼容两天的可见持仓、条件换手及新多腿开均。23日排除旧带早盘再锁，21:16有新计划的5→1候选。27日21:21有1→1候选，夜图还要求在模拟21:39再次撤多以前。规则来自两个已见样本，作者许可与历史页面版本均未证。

[烧碱与焦煤三条仓位链的重放验收](evidence/COUNTER_M_STUDY.md#三条仓位链的候选重放验收)按截图顺序核对可见数量、条件零仓及换腿下界。五种候选均未贯通；烧碱27日仅1分钟确认对上日收盘，夜盘缺再保护。烧碱23日主要差在早盘再锁过早，焦煤23日差在日收未出现只多及后续新空。

[烧碱与焦煤的开平仓下界](evidence/COUNTER_M_STUDY.md#烧碱和焦煤的仓位变化下界)核对七张持仓表。完整同账户情景下，烧碱两次保留空20、平多再开多，各至少40手次；焦煤从双持到只见多，再到新交易日只见今空，至少70手次。两种状态链要求分别处理撤保护、短线退出、保护再加和新方向仓；原图缺行及实际动作仍未知。

[玻璃同一价格路径的保护与止盈计划重放](evidence/FG_SA_PAIR_CASE.md#同一压力的保护与止盈计划重放)复用FG2701于13:49站上836的价格观测。用事前已知且有事后明确确认的两种研究假设，初始单位空腿分别变为多1空1和空仓。只见价格、缺当期计划、晚到计划和同刻确认均未通过。三个作者案例回看仍无法从公开材料判出该次操作的许可。

[玻璃保护与止盈的价格压力对照](evidence/FG_SA_PAIR_CASE.md#玻璃保护与止盈的反向压力对照)用同样的双收定义比较7月8日明确4.0.5锁定用途、9月14日明确4.0.5止盈和10月27日买平行。9月14日09:31站回946早于09:48跌破940，下破全区后未重新站回上沿。价格与近似关键K无法解释三个窗口中的动作选择。

[玻璃14:08买平的三图对照](evidence/FG_SA_PAIR_CASE.md#玻璃1408买平的三图对照)从可见报单编号确认前两张图共享四条回报，收盘图新增玻璃买平。两张主持仓表少128手，可由五个消失的方向行对平。只有同账户、完整持仓且该订单是唯一玻璃动作都成立，才可推出此单20手。回报分钟前已收过M区上沿844，但未持续两个分钟收盘，也无四种近似Keybar确认。

[焦煤与菜油两条日盘空腿的时钟](evidence/PORTFOLIO_EXPOSURE_STUDY.md#焦煤与菜油两条日盘空腿的时钟)使用E11的空腿开均和E49的各行报价。菜油若以14:45确认解释40手整腿，至少12手需要更早的可用价格。假设晚图缺行来自同账户撤空，菜油21:30的5分钟确认可早于所有单行报价候选，焦煤同周期在该窗口则没有候选。两个空腿晚图数量及真实恢复许可仍未知。

[10月9日日夜图同向腿留存](evidence/PORTFOLIO_EXPOSURE_STUDY.md#10月9日日夜图同向腿留存)把已定位的焦煤双腿前后图扩展到同屏五品种。均价与行情排除四个品种夜盘整腿重建，加入日图今仓后焦煤留存下界由1手升到14手。若同账户、15:00报价与持仓同步且两图今昨仓准确，五条可见同向腿均须全量承接。焦煤和菜油的晚图缺失空腿仍保持未知。

[收回边界后再穿越的检验](evidence/PORTFOLIO_REPLAY.md#收回边界后再穿越的恢复检验)将同一口径用于焦煤两例、PVC负例及九品种冻结窗口。增加再穿越要求后，焦煤JM2509的10:43候选消失，JM2601由09:16推迟至10:12，PVC明确未解锁的10:57候选仍在。再穿越可留作个别计划的条件，不能作为九品种默认许可。

[焦煤、PVC与玻璃的恢复价位用途](evidence/FG_SA_PAIR_CASE.md#玻璃压制后破-878-的计划对照)交叉核对发布时点和价位角色。焦煤1025.5早于候选公开，仍缺4.0.5身份与许可。PVC两档是盘后回述的目标进度，原计划与持仓图仍缺。玻璃4.0.5常驻篇给出压制882–886并破878后观察解锁，邻近日资料支持以FG2701做价格对照，但无法绑定文章实月。对照中发布前最后收872，发布后完整观察窗始终低于878，没有新破位。

[关键 K 等待价格确认的有效期](evidence/PORTFOLIO_REPLAY.md#关键-k-等待价格确认的有效期)在同一条件下重放焦煤、PVC、烧碱和橡胶。限制在形态后下一根同周期 K 收盘内，保留焦煤 JM2509 的10:43与10:45分钟候选，也排除PVC的09:31旧候选。PVC明确未解锁的当天仍出现10:57候选，恢复需要判明当前计划许可及价带用途，暂不按形态有效期放行。

[分钟恢复的波动与降周期条件](evidence/PORTFOLIO_REPLAY.md#分钟恢复的波动与降周期条件)复核五个既有快确认候选。形态前超ATR14只满足烧碱一条及焦煤较晚一条，按整交易日开场振幅衡量收窄仍会接受PVC已知未解锁样本。作者明确披露的商品降周期主要针对保护，本轮不把波动代理接成自动解锁许可。

[明确许可下的分钟恢复](evidence/PORTFOLIO_REPLAY.md#按当期许可启用分钟恢复)接入两腿研究回放。当次许可必须指定价位和1→1或5→1；价格仍需同段新穿越与连续两根分钟收盘。三案未知或拒绝均无建议，测试许可下烧碱14:08、焦煤13:44出现候选。PVC明确未解锁当天也能在反事实允许下给出候选，继续保留独立许可和确认。

[烧碱和焦煤持仓之间的恢复周期](evidence/PORTFOLIO_REPLAY.md#烧碱和焦煤持仓之间的恢复周期)复读焦煤前后公开原文与烧碱归档。烧碱午后虽有5分钟价格条件，却无5分钟空向关键K；焦煤在两个较低目标端点上有14:45候选。两案都缺能绑定当期许可、账户和实际撤腿的证据，保留快确认作为独立候选。

[当期价位许可的九品种管理回放](evidence/PORTFOLIO_REPLAY.md#当期计划的恢复许可接入持仓管理)新增独立研究版本。锁定后只按已知且匹配当前合约、原计划及本次锁定的许可端点评估恢复。PTA研究场景在许可未知或拒绝时维持双腿至独立退出，指定6550并模拟确认后于21:35只撤保护空腿。九品种仍无可准入的同期作者许可记录。

[焦煤与橡胶原方向恢复对照](evidence/PORTFOLIO_REPLAY.md#焦煤和橡胶的恢复区与两条形态时序)把两条规则移到有明确恢复语境的案例。焦煤自述已于午盘前解锁，1072近沿只在允许早先形态时有09:16候选，1061远沿均无。橡胶恢复近沿两路均为10:15，远沿两路相差38分钟。结合PVC未解锁负例，单靠收紧关键K时序和统一使用远沿都不足以决定恢复原方向。

[PVC 与烧碱恢复负例](evidence/PORTFOLIO_REPLAY.md#pvc-与烧碱恢复负例)用同一冻结规则复算四个实月交易日。PVC 明确未解锁当天，近沿两种形态时序都给出候选，远沿均无。烧碱明确禁止恢复原空当天没有候选，翌日若沿用旧价带和旧形态才有候选。价格与形态仍只用于观察，恢复许可由当次原计划独立提供。

[九品种旧形态存续和破位后新形态对照](evidence/PORTFOLIO_REPLAY.md#旧形态存续和本轮破位后新形态的对照)在同一两根分钟收破门槛下，宽口径5个合约有候选，严格口径3个。菜油、橡胶分别晚6与19分钟，焦煤、纯碱严格分支为空。铁矿夜盘21:22仅宽口径能在模拟许可下撤多；真实作者撤腿仍待证。

[铁矿夜盘形态存续与目标近沿](evidence/I2701_OCT_CASE.md#夜盘形态存续与目标近沿的再确认)逐一复核31个报价候选。22:10部分报价锚的两套形态近似仍可用，最后可知收盘却恰为662.5，近沿严格收破已经结束。所有候选都没有当前破位之后另起的新形态。夜图多腿未列，实际撤腿仍未知。10月16日新正文另明确保护带先于M带。

[菜油与橡胶夜盘双持后的次日观察](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油和橡胶共用夜盘表后的次日价位)对照同一4.0.5夜图，原空40/20手可条件式追溯至日图，次日没有足够的持仓后像。菜油只过分水岭近沿，橡胶早盘收破M远沿、午后再回落。附加10月13日橡胶公开先锁自述及下一段保护参考，两者各有时钟。

[同一时间轴比较短线退出与保护留存](evidence/PORTFOLIO_REPLAY.md#同一时间轴的抓m退出和保护腿留存)复用九品种冻结回放。焦煤18组假设中15组、烧碱2组中1组，在只退出指定短线时与整腿退出的剩余仓位不同。其余七合约的短线归属与数量未识别。五次基线清双腿仍按原三类原因显示，未作为作者抓M动作。

[抓M退出按手数归属投影](evidence/COUNTER_M_STUDY.md#两类多腿归属下的短线退出和剩余敞口)并列焦煤两组和烧碱一组持仓。JM2601在假定原空20仍在时，只退新多2可保持20对20；退全部22则只剩空20。JM2701可留旧多0–15手，若仅旧多提供保护，退新多后净空5–20。烧碱夜盘多20全为新，仍需识别保护或短线用途。所有作者退出数量及实际净仓保持未确认。

[短线风险与原方向恢复的价格时钟](evidence/COUNTER_M_STUDY.md#短线风险出现与原方向恢复的价格时钟)补验JM2509的先行风险与新趋势路径：日盘严格收过1155.5却未触1173。SH2609跌出极端M后仍未触原空恢复区。保持短线退出、原计划恢复及新机会分别核验，实际撤腿待证。

[焦煤午盘双持后的两道价格条件](evidence/JM2609_MAY_CASE.md#9-午盘双持后恢复能否等到另一道破位)将菜油的先压制再破位候选移到JM2609明确4.0.5的案例。四组分水岭及目标配对均没有同段完整链条。晚间21:11的破位先被收复，午后14:00破位Bar在13:59压制候选可知前已开始。午盘到收盘旧空手数有条件界限，实际撤去多腿仍未定位。

[菜油原空恢复和烧碱对照](evidence/PUBLIC_CONDITIONS.md#菜油两道价位的实际先后与烧碱对照)按I11拆开9010–9043压制和8969新破。盘前先破不具备已观察到的压制前序；12月18日第一、第二次破8969先收复，第三次有新的空向近似。烧碱明确等待原空恢复时，全交易日虽有空向近似却未触所述位置。实际撤腿、许可和版本绑定仍待证。

[菜油暂锁后解锁抓M的两个价格基准](evidence/PORTFOLIO_RECONSTRUCTION.md#原多保护带压制与次日破前低)将同一套回探压制口径移到4.0.5明确自述。旧保护带的回区再破加1分钟空向近似只出现在6月4日夜盘。次日09:01首根已收破前低10230，白天始终未回到前低以上，也未回到旧带。早盘M分类、原腿撤动与空向短线许可各自待绑定。

[破位后压制的两条价格路径](evidence/FG_SA_PAIR_CASE.md#七月趋势延续与破位后压制)补入7月28日作者复盘，区分900–902旧趋势描述与904–907新参与前置。7月28日全日最高898，次日全日最高891，两个观察窗都没有对应的新破位压制。8月玻璃假破位两条口径均未完成，PVC09:13–09:15只满足允许回区再破的价格解释，VPLUS及原版动作保持未知。

[玻璃和纯碱八月假破位与等待](evidence/FG_SA_PAIR_CASE.md#八月假破位结束空向及等待新许可)新增五篇作者正文。玻璃870有两根分钟严格收破，其中一次是相邻分钟新穿越，作者仍判假破位并换盘整模板。纯碱回述924–927保护旧空，下一交易日继续等强弱分化。实际撤腿、是否全平和适用子版本仍缺。

[部分换腿顺序与盘中敞口](evidence/PORTFOLIO_EXPOSURE_STUDY.md#部分换腿顺序与盘中敞口)按旧腿和三段新增量重放菜油、焦煤、PVC及铁矿。前三条可见腿均排除从零整建，反向未列因此不算总净仓。铁矿双腿端点净0，在固定原空的部分换腿情景中仍可暂时净空或净多最多15手。动作顺序和原版许可待证。

[九品种旧腿留存价格对照](evidence/PORTFOLIO_EXPOSURE_STUDY.md#九品种旧腿留存与整腿替换的价格对照)将前后开均联立，并用中间可用行情约束新增腿。106条方向对照中11条收窄，菜油27日午盘至收盘40手空至少留存35、焦煤20手多至少留存5、PVC40手多至少留存7。PTA两图的34手多至少留存19，早图逐行系统身份未知。价格只作必要条件，不能计作者动作。

[焦煤、烧碱和铁矿跨夜保护的逐腿对照](evidence/PORTFOLIO_REPLAY.md#焦煤烧碱和铁矿跨夜保护的逐腿对照)用同一双腿回放比较原样保留、撤保护及重新保护。焦煤在旧腿开均和今仓上排除整条空腿夜间重建。烧碱对保留旧多和只撤不加均不相容，给两个夜盘时钟各得12/12和11/12。铁矿未列多腿，31个单行报价均不能区分保留或撤掉。跨夜换交易日只改变今昨仓口径，实际换腿仍须独立证据。

[焦煤JM2605跳空前后的两腿边界](evidence/JM2605_PERIOD_RECOVERY.md#9-2月4日夜盘跳空前后的两腿边界)核对了2月4日低开9点前后的44手空腿及次日日盘今多。按截图相同腿身份及均价，夜图空腿至少24手要用到此前价格；日图空腿若解释为14:09触区或14:16形态之后整腿新建，至少差13手。2月5日的44手今多至少26手需要日盘价格。旧腿承接、夜盘新增保护和次日动作身份仍分别待证。

[焦煤8月31日提前保护与开盘跳空对照](evidence/PUBLIC_CONDITIONS.md#焦煤8月31日提前保护与开盘跳空对照)复算I05的1674.5–1684.5。8月31日早盘较夜收仅高开1.5点，省略夜盘才得到45点开差。09:01和09:02两根分钟K先后覆盖价带两端，09:47发帖显示时间之后的当日日盘未再入区。四套近似未见发帖前空向确认，仍不能判定作者的常规保护或GAP例外实际成立。[橡胶对照](evidence/PUBLIC_CONDITIONS.md#橡胶低开后的系统锁定对照)新增系统在L段下方触发锁定的作者自述，当日早盘实际低开50点，子版本与动作分钟未核实。

[橡胶与PTA的换月对照](evidence/PORTFOLIO_RECONSTRUCTION.md#橡胶与pta的公开合约交接)显示，橡胶跨合约拼接会凭空出现915点开盘上涨，同一RU2701的开盘变化为0；PTA的rank1切换比现存10月改写公告早60个自然日。橡胶另有未触M却锁多及解锁回述，子版本和实际时点仍待证。

[烧碱2609、2611、2701的公开跟踪交接](evidence/SH2701_OCT_CASE.md#烧碱260926112701的公开跟踪交接)补齐中间的SH2611。8月13日21:19作者仍让读者按09看价格，当时本地rank1对应的新交易日已切2611。10月2701的20手旧空开均1720在19日计划前后都相容，从21日交易日起全量新建则不相容。实际迁仓、16与20手的改变原因待证。

[换月前后的可见手数与组合容量](evidence/PORTFOLIO_EXPOSURE_STUDY.md#换月前后的可见手数与组合容量)对照8月午图及10月4.0.5封面表。七个可比品种中六个同手数，烧碱从可见16到20。若假设可比账户及策略身份，固定每品种手数和统一缩放都无法解释两期展示。1月相关阅读提及当时组合负载已满，具体预算及调整规则未知。

[焦煤旧多仓与强侧目标扩展](evidence/PORTFOLIO_RECONSTRUCTION.md#焦煤旧多仓与强侧目标扩展)将8月11日午图八个商品报价对齐11:30收盘。焦煤多20和焦炭多10均为今仓0。下午14:08才触及作者盘后回述的新强侧区，15:00才到远沿。现有材料可分别验证持仓前像和目标触达，实际目标生效时点与保护动作待证。

[PTA暂停空向参与与暂停公开价带](evidence/V_TA_CASE.md#pta暂停空向参与与暂停公开价带)用同一条件检查器分辨6月实名5.0暂离空单、7月回补价带仍测试及10月不发布新区间。7月2日行情已严格收破参考远沿，仍缺原计划正文、系统身份和恢复许可。6月披露中的另一系统保持未知。

[PTA暂停发布新区域时的隔周持仓延续](evidence/V_TA_CASE.md#暂停发布新区域期间的夜盘至早盘留存)复读10月26日10:09图的多34、今34、开均6548。23日晚与26日早盘属同一交易日。按同账户及各行报价同期，严格和宽放窗口均至少要保留夜盘19手，排除全清后从零重建34手的价格解释。实际旧仓防护和复模仍待证。

[菜油目标兑现、保护搜索和实际锁定](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油空头双目标与后续保护的独立证据)补入5月22日4.0.5持空案例、7月24日两系统应对及八个实月交易日。前案两档目标均已兑现，正文仍写等待止盈和锁定。7月17日保存明确保护搜索区，7月23日回看时开段即在旧区下方，价格先处于区外与真正从接近侧提前保护的意义不同。跨日原仓、实际保护信号及动作时刻待证。

[菜油、玻璃和烧碱的新旧保护腿对照](evidence/PORTFOLIO_EXPOSURE_STUDY.md#三品种保护腿来源与许可适用范围)按菜油行报价分别截到22:07和22:10。即使把首次触分水岭的整根分钟纳入后段，两种窗口都至少需要5手早价，并至少有12手价格低于10240，两项界限不能相加。玻璃允许保留部分旧多，但空腿前像不支持完整账户链。烧碱两段许可只作为已锁种子下的条件演练。

[烧碱日夜两段许可联动重放](evidence/SH2701_OCT_CASE.md#日盘撤保护与夜盘再加的独立许可)从午盘双持开始，分别测试日盘恢复和夜盘再保护。只给夜盘许可时，投影仍持旧多20；两个阶段都给测试许可后，旧多0、新多20，符合夜图的今仓数量约束。14:08与14:34、21:21与21:29仍无法凭已知原件择一。

[焦煤近沿恢复与 PVC 未解锁对照](evidence/JM2601_RECOVERY_CHAIN.md#13-近沿恢复与波动门槛的交叉对照)在焦煤午盘自述前找到09:15、09:16及10:11三条收在1072以下的近似形态。两次15分钟振幅连缩只放行10:11，当轮却只有一根收破；PVC 4.0.5明确未解锁当天能通过开场振幅收窄口径，烧碱明确等候原空恢复当天虽有连缩却未触区。继续分别评估有效价带、波动、关键K与许可，不把任何一项写成组合默认解锁条件。

[烧碱原空禁解锁的波动与价位对照](evidence/SH2701_OCT_CASE.md#原空禁解锁时的收缩与价位)复算7月24、27、28日。27日交易日已有连续两次15分钟振幅收缩和空向几何，仍未触1859–1870，当日作者不允许恢复原空。28日两条5分钟形态确认恰收1870，严格收破在后，仍缺该区当日有效性与实际动作。

[焦煤波动收缩与恢复信号时点](evidence/JM2605_PERIOD_RECOVERY.md#8-波动收缩检查时点)复算两篇JM2605计划。1月7日22:09及22:10的多向候选在形态前与确认前分别只能看到19.5和27.5点的15分钟振幅，简单收缩口径由满足变为不满足。1月29日则只有1分钟几何能排出条件先后。波动稳定保留为恢复前置，实际判断时点、阈值和解锁仍未知。

[焦煤日夜持仓报价与恢复时钟](#焦煤日夜持仓报价与恢复时钟)将10月9日的日图五行报价唯一对到15:00。该刻才确认的15分钟空向候选无法解释图中已经显示的今空20手。夜图前有5分钟形态加1分钟多向确认，固定5分钟或15分钟收盘候选均较晚。BD红叉消失仍不能绑定时点或用于自动恢复原多。

[纯碱 BD 提示和品种页时间](evidence/FG_SA_PAIR_CASE.md#纯碱-bd-提示与保护价带的时间校准)用四条同文验证品种页比北京时间早8小时。10月16日的15分钟绿叉更可能是盘后复述，现有证据只能记录禁止追加空头及有条件考虑保护。10月19日的两档保护无同交易日发帖后新接触，20日先触延后档、后触提前档，四个多向关键K候选口径均未确认。BD公式、准确时点和原版自动化关系待证。

[玻璃与纯碱的双向确认顺序](evidence/FG_SA_PAIR_CASE.md#先恢复再保护的顺序对照)对照6月玻璃锁定自述和10月两品种持仓窗口。四套几何在三个合约日均无先空向确认、后出现新多向形态的完整组合。6月玻璃部分候选确有双向确认，但多向早于空向。10月纯碱早图在同账户假设下显示旧空已换，不能当作只撤保护多腿。恢复、再保护和退出后重新开仓继续按原腿证据区分。

[烧碱提前保护后的撤腿条件](evidence/SH2701_OCT_CASE.md#提前保护后的撤腿条件对照)在同一笔21:25模拟首锁后比较了六个价位条件。旧规则在5分钟收盘恰为1490时撤腿，六个区外收盘候选均继续持锁，夜图整分钟且开均价相容由3/12增至12/12。六个候选的次日日盘路径有四种，28日收盘正文只能确认组合敞口下降，不能据此选择烧碱撤腿规则。

[九品种提前保护与烧碱夜盘留存](evidence/PORTFOLIO_REPLAY.md#九品种提前保护与烧碱夜盘留存)将明确区前文字、同段未到近沿及反向近似确认接入同一重放。5分钟无新增模拟锁定，1分钟只令单位旧空烧碱模拟两次锁定。第一笔21:25后，旧恢复规则使12个截图报价候选中仅3个整分钟仍显示双腿，一个分钟跨模拟撤腿；图的具体时刻、原版信号及真实恢复仍待证。

[九品种保护价带用途与区外开盘重放](evidence/PORTFOLIO_REPLAY.md#九品种保护价带用途与区外开盘重放)复算36个合约交易日。冷启动原基线5次模拟锁定均未进入普通保护路径。8个截图方向的单位旧仓中，橡胶宽口径模拟锁定两次，普通保护组均排除：一次确认在保护带外，另一次处于M区且该段未触保护带。提前保护、原版恢复许可及真实换腿仍待证。

[纯碱与玻璃的保护区和 M 区](evidence/FG_SA_PAIR_CASE.md#纯碱与玻璃的保护区和-m-区)新增两篇原文。纯碱保护与M参考共用1087，但触价不等同于M确认，回补另等强弱分化。玻璃保护带与趋势参考重叠，7月22日开盘及前收均在区上，该日无入区；较早触及仅作回看。菜油和PVC对照保留反向短线、原向解锁及回补各自前像。

[RU2609 的版本参与和持仓用途](evidence/COUNTER_M_STUDY.md#ru2609-的版本参与和持仓用途)补到4月21日作者早期自述，两套未命名系统都抓到前一波起爆M。4月24日才有4.0.5锁定、5.0止盈的明示区分，6月23日仅点名4.0.5抓M的组合用途。M标签不充当系统身份，原腿、保护腿与独立短线仍需要前后仓位和回报。

[橡胶与烧碱的 M 分类、回归和趋势恢复](evidence/COUNTER_M_STUDY.md#橡胶与烧碱的-m-分类回归和趋势恢复)新增两条橡胶作者详情并复算七个交易日。橡胶10月28日按突破M区处理，烧碱6月5日仅入弱侧区已判M；橡胶6月23日虽整个午后收在分水岭下方，独立空方目标未完成，作者仍判盘整。分水岭、弱侧M、强侧目标和恢复参考保留各自用途，抓M许可仍待证。

[烧碱弱侧 M 分类和原空恢复](evidence/SH2701_OCT_CASE.md#烧碱弱侧-m-分类和原空恢复)补得SH2607的6月5日复盘：日高1955进入1950–1964，作者已判为M，未触远沿且三套口径均无区内多向确认。同合约4月30日另有锁定自述，SH2609的7月27日则明确原空不可解锁。将M分类、保护与恢复分开判定。10月27日14:22原帖附件仍缺，14:08与14:34保留为恢复候选。

[九品种证据与同屏敞口](evidence/PORTFOLIO_RECONSTRUCTION.md)汇总常驻和备选栏目、版本动作、持仓展示和九品种的本地行情对照。作者材料支持按品种分别保护与开放敞口，组合风险配置仍未知。菜油、烧碱、铁矿和玻璃的案例不能用同一确认口径解释。PVC三条分支分别保留价格时序，PTA暂停提供新区域时仍有当日持仓展示。跨品种作者动作匹配分母仍为空。

[九品种统一回放](evidence/PORTFOLIO_REPLAY.md)包含作者资料叠加、人工未确认和模拟确认的同窗对照。5个模拟锁定周期均以清掉双腿结束。[锁定退出专项](evidence/LOCKED_EXIT_AUDIT.md)用同一前像逐项比较期限、环境和目标，单项对照支持优先进一步检验锁定期间的计划期限。

[锁仓期限对照](evidence/HOLD_CLOCK_STUDY.md)已实现两种独立计时解释。九合约两段行情共3,726根5分钟Bar。10月两种解释均令烧碱模拟恢复原空、令PTA延迟15分钟清仓，11月对照动作一致。两种解释仍并存，作者期限公式待证。当前优先识别菜油、焦煤从原方向保护进入反向抓M的许可。

[反向抓M研究](evidence/COUNTER_M_STUDY.md)已核对菜油与焦煤五个实月合约、七个窗口。独立条件重放已覆盖九品种12个情景，能区分原向恢复、反向短线和退出后回补，作者动作匹配仍无合格样本。[JM2601结构与共振、以及跨案例检验](evidence/JM2601_RECOVERY_CHAIN.md)识别出JM2601的09:45同根候选。在JM2509和PS2508历史行情中两种确认均出现，仍不能确定作者采用哪一种。下一步识别「结构已出现后，何时仍应跳过或允许再参与」的明确规则。

[右侧参与研究](evidence/RIGHT_SIDE_STUDY.md)新增方法及焦煤原帖，复算焦煤、PVC、橡胶、烧碱。独立条件重放已覆盖九品种13个情景，分别评估右侧新增敞口、原仓持有和锁仓保护。3条右侧情景有明确禁追限制、10条待证，且没有生成持仓动作。

[九品种双腿数量与开仓均价核验](evidence/PORTFOLIO_EXPOSURE_STUDY.md)对照九张持仓表。数量可读的同合约双持共15组、均等量，其中10组来自4.0.5封面表。烧碱原空腿字段最稳定，反向多腿出现间隔及开均变化。玻璃与PVC手数可保持不变但开仓均价改变。

[完整截图行数与组合状态核对](evidence/PORTFOLIO_EXPOSURE_STUDY.md)对平九张表的91行。4.0.5封面图有全部可见合约等量双持、双持和单侧并存、以及未见双持三种状态。6月16日正文明确支持部分品种锁定与其他品种开放并存。组合总风险门槛、真实账户覆盖和统一开关仍待证。

[九品种手数归一](evidence/PORTFOLIO_EXPOSURE_STUDY.md)用归档规格复算四张4.0.5封面表。即使允许半手取整差，同额开仓名义金额和同额每跳金额在各表均无解。重复出现的八个品种手数在该窗口内按品种稳定。PTA只有一张图，作者初始手数、实际保证金和组合预算仍未知。

[保护区间金额对照](evidence/PORTFOLIO_EXPOSURE_STUDY.md)区分从开均到保护区与从当时市价到保护区。22日五组旧空腿的保护区均落在开均获利一侧。27日同步报价下，铁矿与橡胶的单腿不利金额范围在两个观察点均不重叠。该结果支持分别保留风控区和手数配置，实际入场风险预算待证。

[分品种手数回放](evidence/PORTFOLIO_REPLAY.md)已经将观察到的八品种手数应用到冻结动作后的研究仓位，独立核对总手数、净手数与原方向恢复。PTA默认规模未知，34手仅可在10月23日单一周期启用。动作和时点仍来自原研究报告。

[作者可见持仓与模拟状态](evidence/PORTFOLIO_REPLAY.md)在三个报价锚核对19个合约展示。基线中15条对应模型此前已清仓，三种锁仓计时在这些锚的状态相同。铁矿、烧碱空腿数量与开均在首夜和三个锚重复。

[铁矿和烧碱旧仓延续](evidence/PORTFOLIO_REPLAY.md#铁矿和烧碱旧仓延续)已完成该对照。承接旧空腿可以解释两个品种六次可见空腿的数量和开均。烧碱1分钟方案推演出27日午盘锁定和14:08恢复空向，两种确认口径都漏掉铁矿27日的多腿。[铁矿保护触发窗口](evidence/I2701_OCT_CASE.md#26日夜盘至27日午盘的保护触发窗口)进一步排除了日盘首触667后才形成整条可见多腿的价格解释，夜盘回落后加腿与日盘提前保护均待证。[菜油提前保护交叉验证](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油提前保护与常规关键k的交叉验证)将近区可选许可与空V+确认分开。实际近区上午已触及，旧近似当日仅14:11给出快确认，信号收盘高于近区49点，保护动作仍不可判定。

[烧碱原空保护与新增许可](evidence/SH2701_OCT_CASE.md#22日原空保护与新增空头许可)用相同的条件重放分别评估早晚计划。白天在披露情景下禁止新追空，旧空保护仍不可判定；晚间进入新保护区，未观察到多向快慢确认。夜盘开仓均价首次价格相容的分钟为22:08。[三品种保护许可与组合敞口](evidence/PORTFOLIO_REPLAY.md#三品种保护许可与组合敞口)已用一个条件合同重放四个证据窗口，并用同一张快照验证逐品种锁定对敞口的作用。[九品种外部保护确认连续重放](evidence/PORTFOLIO_REPLAY.md#九品种外部保护确认连续重放)已接入独立研究版本，完成烧碱测试锁定、恢复、退出组合核验。[周期选择对照](evidence/PORTFOLIO_REPLAY.md#保护信号的周期选择对照)找到菜油10:33的1分钟近区内包确认；铁矿及烧碱均无对应几何信号。下一步验证降周期的可计算条件。

[烧碱与橡胶跨夜M区对照](evidence/SH2701_OCT_CASE.md)显示，22:12帖已经展示两品种等量双腿，发帖前行情均未触及各自的M下界。烧碱直到28日收盘也未触达该M区。后续找到[橡胶28日单品种复盘](../lms-source-archive/03-单品种分析/2026-10-28/橡胶/S5359046580243515.md)，作者确认突破19515–19610后按M和盘整对待，抓M为可选短线，是否参与不详。次日早盘越过19610，按当时的5分钟形态口径，下午第一个新多向近似确认收19535，已回到区间。28日组合遇M自述的具体合约仍未知。

[ATR14与跳空对照](evidence/PORTFOLIO_REPLAY.md#atr14与跳空的降周期候选)复算了四个保护窗口和九品种同日背景。菜油1分钟形态前已超过候选阈值，烧碱双腿展示前未超过。同日九品种有六个超过，无法单独定降周期或保护。[保护区顺序对照](evidence/PORTFOLIO_REPLAY.md#保护区先触与区内收盘的对照)复算九个案例，分别保留先触区和确认在区内两条解释；纯碱、烧碱和铁矿均无现有形态候选。[首夜共同窗口复核](evidence/PORTFOLIO_EXPOSURE_STUDY.md#首夜八品种保护腿的共同窗口)显示按图中开均，同批八条保护多腿至少需要60分钟价格区间。共同风险与逐品种分批处理仍可并存。

[共振与局部锁定](evidence/PORTFOLIO_EXPOSURE_STUDY.md#共振背景下的局部锁定与继续开放敞口)新增焦煤、PVC、菜油、PTA四案行情对照和节前部分锁定、资金有限时的三档优先级来源。共振描述与品种级保护时间仍分开。优先级只确认在作者指定半周的资金条件下使用，尚无永久权重或系统版本依据。

[资金受限时的新增机会排序](evidence/PORTFOLIO_EXPOSURE_STUDY.md#资金受限时的新增机会排序)复用九品种冻结回放的41条模拟进入和42条管理记录。三组同刻竞争中，假设只剩一个名额时，借用历史梯队和反序对照会给出不同入场建议。排序层不接收保护、恢复或退出动作。这一结果验证研究接口隔离，原版组合资金对保护腿的影响仍待证。

[纯碱新交易日多腿](evidence/FG_SA_PAIR_CASE.md#纯碱从空腿展示到新交易日多腿)把旧计划的空方保护、新计划的多循环及两张4.0.5持仓分开。23日夜盘开均963与21:18及21:20收盘确认后才开始形成整条腿的解释不相容。更早参与或盘中触价仍保留为候选，空腿如何退出尚未确认。

[纯碱双方向确认](evidence/FG_SA_PAIR_CASE.md#纯碱空腿和双方向确认对照)补齐26日夜盘空腿开均960的价格窗口。先等本夜盘触回分水岭无法解释整条空腿。同一套1分钟关键K加紧邻收盘在多空两晚均无同向确认。待验证旧交易时段的许可能否延续。

[跨时段与五腿价格窗](evidence/FG_SA_PAIR_CASE.md#日盘许可与同夜五腿对照)区分了玻璃夜盘入区、焦煤夜盘首根收破、纯碱开均早于夜盘入区三种情况。加上同图菜油和PVC，五条可读今仓腿的最窄价格包络含7根连续分钟。无法由这些样本统一判定日盘许可延续、夜盘重新确认或组合同步。

[焦煤分水岭回归前的可见多腿](evidence/PORTFOLIO_RECONSTRUCTION.md#jm2701-分水岭回归前的可见多腿)核对27日11:30和15:00的多20、开均1385.25。按同源行情与交易日，至少3手要在11:29触区那根K线开始之前形成。整条多腿无法等回区后再开，保护加腿与退出后试多仍待区分。独立5分钟研究基线因09:45风险失效退出，无法保持与午盘和收盘一致的可见多腿。

[焦煤退出与回补归因](evidence/PORTFOLIO_RECONSTRUCTION.md#0945退出和回补失配)核对原计划下沿1369，以及09:50环境、10:40时限和11:30目标三条独立条件。退出后至午盘没有基线可用的5分钟多向确认，13:45的确认未突破新区域上沿。另归档9月9日作者明确披露的短线机会难度过滤，待用作盘整及 M 参与的负例。

[焦煤 M 难度负例](evidence/COUNTER_M_STUDY.md#jm2701-难度负例和区内确认)对照9月9日作者称放弃机会与10月23日4.0.5试错。ATR14和开盘跳空的单项条件无法筛掉9月9日。5分钟形态确认落在 M 区内于10月23日出现两次、9月9日为零。该差异尚待更多明确参与样本检验。

[菜油 M 区证据边界](evidence/COUNTER_M_STUDY.md#oi2609-事前区间与空向候选)核对6月5日作者自述的4.0.5反向抓 M。保护区、前低和晚帖所见新节点有不同含义。6月5日日盘未回到保护区，已完成的空向候选出现在区下，原 M 区内条件仍待事前来源核验。

[焦煤原空恢复与反向多 M](evidence/JM2601_RECOVERY_CHAIN.md#10-12月1日原空恢复区与反向多-m-的时序)复核JM2601在09:34至10:04的两个分支。行情只触及1077.5，未严格破位。按同账户保留旧20手并新增2手的假设，开均约束为1084.75，09:43已价格相容，09:45结构确认以后仍有相容价格。作者实际动作与 M 区均待证，优先用其他明确参加或放弃的案例检验反向短线许可。

[抓 M 参与许可与价格路径](evidence/COUNTER_M_STUDY.md#抓-m-参与许可与价格路径)已对焦煤、菜油、橡胶、PVC的七个窗口比较首个越界与连续越界。收回边界和休市后重新确认能排除菜油暂锁日和橡胶的部分研究候选，焦煤9月9日的放弃案例仍通过。新找到PVC在盘整中抓多的自述，以及V2609触及弱侧但未完成的对照。焦煤两例在 M 区内确认上有差异，跨品种尚缺可验收的动作与信号，参与许可仍作为单独条件。

[PVC 区间测试、完成与转作保护](evidence/V_TA_CASE.md#v2609-区间测试完成与转作保护)补核六个V2609交易日。完成组到达区间远沿，测试组仅入区；触远沿还是收盘越过仍无区分样本。6月22日作者复用完成区作反弹保护，6月5日目标兑现后仍披露两套系统各等退出。区间进度、用途与持仓许可分别保留。12月22日夜盘抓多的实月合约和原计划仍未知。

[PVC负例、烧碱和焦煤的解锁边界](evidence/PORTFOLIO_REPLAY.md#pvc负例烧碱和焦煤的解锁边界)用同一规则比较四个交易日。PVC明确未解锁当天有三个近沿候选，烧碱14:08与14:34区分此前已到远沿和当前远沿连续确认。焦煤原文给出近沿提前参与的情景，系统子版本未明。研究继续按当前计划的价带用途选择判定，作者撤腿时点仍待证。

[近沿恢复条件在九品种的适用范围](evidence/PORTFOLIO_REPLAY.md#近沿恢复条件在九品种的适用范围)核对了九品种10月27日的价带用途。23条近沿价格候选均缺当次恢复许可，PVC负例三条也被挡下。焦煤1072的明确说明盘后才可见，09:16只保留回看身份。下一步优先找事前明确哪一边可用于恢复、且其后有原腿与保护腿变化的来源链。

[焦煤早盘1025.5恢复参考与午盘解锁](evidence/SIGNAL_CHAIN_JULY22.md#6-早盘10255恢复参考与午盘解锁)找到同日三条来源链。1025.5的首次触及、严格收过及5分钟内包确认分别为10:34、10:42和10:45。10:42可区分作者公布价位与早盘保护K低点，10:45两价都已满足；取两根5分钟则没有候选。该例为单点且4.0.5未独立绑定，仍缺实盘撤腿时刻。

[焦煤保护空腿的均价约束](evidence/SIGNAL_CHAIN_JULY22.md#7-保护空腿的开仓均价约束)用空16手开均1026.69排除了全部等09:12的1分钟收盘或09:15的5分钟收盘后才形成的解释，宽松口径至少2手和7手需要较早价格。09:11盘中破位相容，分钟内顺序待证，原版解锁时点仍未知。

[六个首夜保护腿的收盘确认对照](evidence/PORTFOLIO_REPLAY.md#六个首夜保护腿与收盘确认的交叉检验)核对同一张4.0.5表及42个逐合约报价截止。玻璃21:12后仍须至少7手取更早价格；焦煤1分钟候选至少2手需更早，15分钟候选相容。橡胶仅通过价格，铁矿、纯碱、烧碱未找到现有形态候选。

[三条保护腿的盘中PA与开盘路径](evidence/PORTFOLIO_REPLAY.md#缺少关键k的三条保护腿与盘中pa)区分了铁矿平开在区内、纯碱跳过远沿、烧碱在区内开盘。纯碱21:12盘中上穿可容纳整腿，21:13收盘后仍至少5手需早价；铁矿若用671上穿解释整腿仍缺更早手数，烧碱从未越远沿。独立开盘pinbar及严格外包均未增加候选。

[开盘背景、盘中评级、V+和锁定许可的联合回放](evidence/PORTFOLIO_REPLAY.md#开盘背景盘中评级v和锁定许可的联合回放)将六个可见品种在同一前像下比较。仅反向几何会投影三次锁定；公开分层条件均待证。测试许可只让纯碱和烧碱条件锁定，铁矿缺有效参考。提前保护路径也能在独立许可下重放。

[从收盘旧腿到夜盘保护的两种许可时钟](evidence/PORTFOLIO_REPLAY.md#从收盘旧腿到夜盘保护的两种许可时钟)将同一检查用于27日夜盘。菜油的分水岭未充作保护区，橡胶八个候选都在区上，铁矿缺行未触发恢复。烧碱21:21立即许可和21:29入区后许可分别在21:29、21:39首次容纳整腿开均。两个研究解释均保留，22:12锁定自述没有动作分钟。

[玻璃补发图与烧碱单行报价的开仓时间约束](evidence/PORTFOLIO_REPLAY.md#玻璃补发图与烧碱单行报价的开仓时间约束)新增玻璃37个较早报价候选，全部排除等远沿后从零重建整条20手。烧碱1491的12个候选中，只有最早21:29能区分两条研究许可；其余11个兼容。报价与持仓字段仍未独立同步。

[九品种回放的今仓与开仓均价验收](evidence/PORTFOLIO_REPLAY.md#九品种回放的今仓与开仓均价验收)把原先的方向比较扩展到独立腿身份、手数、交易日和开均。70条可比侧别基线相容3、管理变体5；15组可见双腿中，两版同一报价候选同时相容均为0。橡胶、烧碱的旧保护腿延续可导致夜图今仓不符，复刻需补齐两者的撤保护和新许可。

[橡胶与烧碱保留原空及重建保护腿](evidence/PORTFOLIO_REPLAY.md#橡胶与烧碱保留原空及重建保护腿)用同一原空前像回放烧碱午后撤腿和夜间新许可。四种组合均有条件价格相容，继续保留实际动作未知。橡胶八个确认都在保护区上方，其中三个的形态K触及区带，形成可检验的「形态位置、区外确认」解释。单行报价和作者许可未证，默认规则未变。

[保护区在形态K与确认K间的位置](evidence/PORTFOLIO_REPLAY.md#保护区位置在形态k与确认k之间的对照)把影线、实体和两种收盘分别比较。橡胶两根形态K仅影线触区，焦煤有相似几何但作者说的是ebar。玻璃10月22日四种位置都符合，确认后的价格仍无法容纳整腿开均。保留形态位置候选与作者许可分开。

[首夜玻璃多腿的最晚建立窗口](evidence/FG_SA_PAIR_CASE.md#22日首夜玻璃多腿的最晚建立窗口)对照前后两天保护区和同图纯碱、焦煤。玻璃20今仓的价格最晚需从21:08这一分钟起算，若等到21:12候选至少7手需要此前价格。旧保护区发帖前未触，以保留旧仓解释时也必须区分交易日。早锁与分批仍待作者中间仓位证据。

[同一旧空前像的提前与常规保护](evidence/PORTFOLIO_REPLAY.md#同一旧空前像的提前与常规保护)将两类形态、时点对照与单独许可放入同一重放器。排除报价分钟后，焦煤常规及橡胶、烧碱的提前形态共三案20个价格相容观察点。玻璃常规候选仍过晚，提前时点只在给测试信号和许可时价格相容。铁矿计划冲突和其余缺配对的品种各自保留未知。

[影线触区与区外确认](evidence/PORTFOLIO_REPLAY.md#影线触区与区外确认的独立回放)在同一批增加10月27日橡胶16个严格价格相容报价。八案均保留原重放路径；其余七案在合并情景未被替换。焦煤有镜像几何，但作者ebar定义仍未知。该对照需显式开启，锁定仍依赖测试许可。

[十月开发窗口之外的保护条件检验](evidence/PORTFOLIO_REPLAY.md#十月开发窗口之外的保护条件检验)核对六个其他实月交易日。焦煤换保护参考后从区外提前候选改为区内候选。菜油三条路线均有几何候选，提前候选距区38点；PTA处于退出语境但也存在影线候选。PVC是未解锁的许可反例，仍未取得合格的未锁定反例。

[焦煤保护换档的最晚可用时点](evidence/PORTFOLIO_REPLAY.md#焦煤保护换档的最晚可用时点)复核4月23日原文及附件入口，并在固定行情上枚举潜在换档边界。11:16的区内候选要求新区严格早于11:14生效。菜油有公开发布时间，按当时可知区间重放后没有形态候选。原焦煤VPLUS及实际换档时点仍待证。

[菜油暂锁到空向抓M](evidence/PORTFOLIO_RECONSTRUCTION.md#从暂锁到空向抓-m-的时点与两腿路径)对照旧保护下沿和前一交易日低点。旧线的同段新穿越加关键K在前夜22:00已经成立。前低早盘平开后首次收破，09:11起有新形态，仍缺原版信号和短线许可。撤原多腿与清仓后新开空可得到相同的单位净仓，公开材料不能区分两者。

[菜油多空镜像与橡胶突破时钟](evidence/COUNTER_M_STUDY.md#突破周期与短线形态周期分开核对)复用三实月，对照1／5／15分钟门槛与四种形态确认。OI2605首次越过8814后的两条快慢确认均回区，本轮重新越界后延至14:26／14:30。橡胶15分钟新越界会把1分钟候选从10:40推迟至10:52。旧保护区、短线门槛与实际参与许可独立。

[PVC十二月夜盘抓M](evidence/V_TA_CASE.md#pvc-十二月夜盘抓-m-与回试)用rank-1的V2605核出发帖前21:20／21:21的两条快候选，22:30回试4704后再无新关键K，日终未到下一档。作者已报告参与，后续回试是继续跟踪条件的线索。订单合约、4.0.5身份与原触发区未证。

[PVC四月目标进度跨日对照](evidence/V_TA_CASE.md#pvc-四月目标进度能否跨日用于解锁)检查旧触达是否能准入24、27、28日的恢复。沿用23日到5262会让27日已知未解锁出现三条误放候选。28日只要求第一档、要求两档、再要求第二档当前越界保持有效，分别得到13:49、13:58、14:31。未找到28日可绑定4.0.5的持仓或解锁回报。

[烧碱历史目标与午后恢复](evidence/SH2701_OCT_CASE.md#历史目标与午后恢复的独立门槛)验证双持展示前已经实现1498和1483–1485。只沿用历史进度会保留14:08等三条旧区候选，午后重新收破1498后首个是14:34，延伸目标午后曾重新收过则仅剩14:52。后者确认收1486，已回到延伸区上方，要求持续收在下方时不通过。作者下单时点与有效恢复区仍未知。

[九品种组合恢复进度](evidence/PORTFOLIO_REPLAY.md#九品种历史进度与本轮恢复对照)复用固定价带，把当前近沿、近沿且此前到过远沿、本轮远沿形态分开。三种分别有23、22、14条价格候选。两张图的烧碱、铁矿作独立双腿演练，烧碱模拟撤多由14:08推迟到14:34，铁矿持有两腿。公开条件均未产生仓位变化。

[焦煤1072前夜与早盘恢复](evidence/JM2601_RECOVERY_CHAIN.md#1072-的前夜破位与早盘收破时钟)显示前夜22:52已严格收过近沿，早盘09:15／09:16确认仍在线下，但当前价外段晚于形态开始。午盘前未触1061。17:06文章未能证明午盘前公开许可，原版解锁时点未知。

[明示近沿许可的恢复分支](evidence/PORTFOLIO_REPLAY.md#明示近沿许可的恢复分支)把当前价带用途、已知时点、此前严格收破及人工许可编成独立研究条件。焦煤只在显式构造许可时可投影撤多留空，PVC三条及组合23条宽路径均不能准入。需要一例事前明确指定近沿且可对齐两腿和信号时钟的4.0.5原始记录。

[烧碱三个假设撤腿时点的敞口路径](evidence/SH2701_OCT_CASE.md#三个假设撤腿时点的敞口路径)确认14:08后收平旧远沿1511，14:34后日盘未返1498，14:52后收回延伸近沿1485。夜盘从之前分钟低点反弹45点。恢复前的准入和恢复后的保护需各自判断，当前证据仍不能确认作者撤腿时钟或默认持有门槛。

[玻璃、纯碱与烧碱的再保护对照](evidence/FG_SA_PAIR_CASE.md#恢复后重新寻找保护信号的对照)发现玻璃10:33与烧碱21:21都是触区前的1分钟候选。等触区完成再从零建腿，只和烧碱的严格价格包络相容。纯碱的区外pinbar独立于跨休市的母K，缺可见多腿。三案保留各自价带、信号时点和实际仓位未知。

[旧保护腿留存与新腿分阶段补入](evidence/PORTFOLIO_EXPOSURE_STUDY.md#旧保护腿留存与新腿分阶段补入)联立旧腿和三段新仓的手数、开均及交易日。若所有新补手数都放到第二门槛之后的严格后窗，玻璃须保留2–18手旧多、橡胶须保留2–14手，烧碱在全今仓的同账户条件下则可新建20手。等量锁定是可见状态，具体形成顺序仍待证。

[分阶段保护形成时的净敞口](evidence/PORTFOLIO_EXPOSURE_STUDY.md#分阶段保护形成时的净敞口)将同一批联合手数代入固定空20的持仓，给出保留后补和从零重建的净敞口。烧碱夜图旧多留存0不决定旧多何时撤，等触区才建新腿的情景下，撤出时点未知会让开始阶段的净空范围从固定20手扩大为0–20手。仅为条件投影，未产生作者动作。

[焦煤1061.50保护腿时序](evidence/JM2601_RECOVERY_CHAIN.md#12-106150新多腿受哪些保护时序约束)以28日新多20手与12月1日锁定回述对照。强侧目标未到，若从低点后首个区内形态14:32才开始，至少7手需要更早价格。09:04回区后许可、09:20区下pinbar候选之后均能容纳整腿。焦煤候选在首次回区之后，烧碱候选在首次入区之前，仍需适用价带和许可的独立证据。

[焦煤原多保护的日夜衔接](evidence/PORTFOLIO_EXPOSURE_STUDY.md#焦煤原多保护的日夜衔接)反向核对JM2609的已报告锁定。日盘有带内空向候选，夜盘开在旧区下且整夜未回。21:03与21:11的快候选在21:13首破日低前可知，5→5的21:15在后。已锁仓位承接与利用旧区在新时段加腿继续分开，实际使用哪条路径未知。

[菜油与烧碱保护换档](evidence/PORTFOLIO_RECONSTRUCTION.md#目标完成保护换档与已报告锁定)补核两种作者价带调整和明确锁定案例。OI2609在5月27日已报告锁定，5月28日才出现复用9739–9745的计划节选。烧碱在前夜完成1498后提出弱侧重评，次晨已报告锁定；期间未到早版保护区，新的有效保护位与作者信号仍缺。

[保护价带换档与确认范围](evidence/PORTFOLIO_REPLAY.md#保护价带换档与确认范围)已接入独立研究重放，分开目标、同方向新保护和未知待重评。旧区、旧形态、错误方向和同刻冲突均不能给出锁定建议，人工接受时再验价带。九品种行情仅烧碱的显式测试确认完成了锁定、恢复和退出，实际作者信号仍待确认。

[SH2609 完成区复用与原空恢复](evidence/SH2701_OCT_CASE.md#sh2609-对照完成区复用与原空恢复)新增六条独立作者详情。6月26日明确将1926–1950从空向目标转作原空防守；7月1日明确指出差1点未完成；7月27日极端M回落后仍不可恢复原空，抓M退出另行处理。7月28日近沿确认与穿过远沿相隔12分钟，是否解锁未知。本轮仍未定位SH2701 26日晚重评后的实际保护价带。

[同一双腿前像的原仓去留](evidence/PORTFOLIO_REPLAY.md#同一双腿前像的原仓去留核对)核对烧碱和铁矿分别留锁、撤保护和全清。铁矿午后已低于强侧恢复区却仍展示双腿。烧碱夜盘已触及保护区远沿，图中仍见旧空腿。旧仓终止不能从区域触及或有利方向恢复直接推出。下一步用明确止盈的玻璃案例查找可独立验证的原仓退出条件。

[玻璃止盈自述与买平回报](evidence/FG_SA_PAIR_CASE.md#玻璃止盈自述与买平回报)重获E52和E45两篇公开正文。9月14日系统止盈明确，数量与实际回补未知。10月27日回报图的14:08买平指向关闭空腿。若其属于当日且对应午盘所示空腿，假设回报分钟的行情高于开均，和止盈方向不符。22:10:35卖开跨三张图重复，当次退出原因、实际仓量和回补仍待证。

[PVC 止盈与换仓](evidence/V_TA_CASE.md#pvc-止盈卖平与同手数换仓)将五图的卖平去重为一条。若同账户，26日晚今仓40排除此前的5045旧40手仍在。到27日午盘开均降至5078.4，价格区间给出至少14手替换的条件下界，仍容许全换。同一手数、同一方向不足以认定原仓延续。

[九品种留存与换仓对照](evidence/PORTFOLIO_REPLAY.md#九品种原仓留存换仓和保护腿对照)统一核对47组相邻合约观察及11组收盘到下一交易日的权威时段。42个侧别得到条件留存范围，其中23个排除全换，7个要求至少移除一手，另有菜油和玻璃各一个前提冲突。烧碱旧空的留存和反向腿是否撤掉仍分别判断。

[铁矿、烧碱同规则带仓](evidence/PORTFOLIO_REPLAY.md#同一退出规则下的铁矿和烧碱带仓回放)显示初始化后首根完成Bar就会触发代理全平。[原仓全平与反向保护分开回放](evidence/PORTFOLIO_REPLAY.md#原仓全平与反向保护分开回放)保留该代理风险的诊断，旧仓清理须有独立条件。六个报价锚的原空数量变为相容，三个明确展示的多保护腿仍未对上。[按保护腿开仓交易日复核](evidence/PORTFOLIO_REPLAY.md#按保护腿开仓交易日重新判定候选)确认铁矿缺同交易日新保护候选，烧碱午盘相容的1分钟加多建议晚于早盘双持展示。优先核对保护首次出现前的有效价带、V+与降周期条件。

[空方目标兑现与反弹中断的两组4.0.5见证](evidence/PORTFOLIO_REPLAY.md#空方目标兑现与反弹中断的两组405见证)补入纯碱SA2605与烧碱SH2607作者原文。前者披露原方向目标兑现后的提前锁定，后者用弱侧中断区解释锁定。五个合约交易日的价格不支持一律等待M段或弱侧区远沿，最早区内确认也无法定位实际锁定。

[铁矿与烧碱的保护手数时点约束](evidence/PORTFOLIO_REPLAY.md#铁矿与烧碱的保护手数时点约束)加入显示精度、合约每跳和整数手边界。铁矿11:29完成K可知以前至少需形成8手，整腿最晚可行分钟起点为11:18。烧碱需要排查至09:29及以前的候选，目标推进与旧区触及仍不足以选定信号。下一步优先比较缺失的反向确认形态，保持作者计划参数和近似几何各自独立。

[反向保护形态的跨品种对照](evidence/PORTFOLIO_REPLAY.md#反向保护形态的跨品种对照)固定比较两种严格外包与旧关键K，共五个合约交易日。两种外包均无法解释铁矿、烧碱与作者明确称ebar的焦煤窗口。烧碱SH2701补出更新前21:16的1分钟内包候选，价格相容。保护许可和形态周期仍待核，优先查该时段的作者图解或同步持仓。

[夜盘持仓图检验早期入锁候选](evidence/PORTFOLIO_REPLAY.md#夜盘持仓图检验早期入锁候选)核对26日22:04的4.0.5图。22:03仅八价区间相容，图内两品种只列空腿。若是同步完整账户，烧碱21:16形成后连续持有的解释不相容。铁矿、烧碱剩余夜盘和次日日盘各自都容得下后图开均，但晚间切点后均无既有形态候选。

[弱侧换档与返回价带](evidence/PORTFOLIO_REPLAY.md#弱侧换档与返回价带的价格对照)补入三条烧碱与焦煤作者说明。另选价带、原价带升级及跳空导致旧区改作M需独立表达。铁矿没有完成整个空方目标，排除以全区完成为前提的复用候选。烧碱若把新空方目标复用，远沿触及与严格收破两种条件分别给出夜盘22:20和次日09:09的有序范围确认，均只是研究价格路径。

[夜盘收盘报价与次晨保护](evidence/PORTFOLIO_REPLAY.md#夜盘收盘报价锚与次晨保护)复算得到26日23:00唯一的六价共同锚。仓位同步且为同一完整账户时，烧碱22:20和铁矿22:09加腿后持续持有至日盘的解释不成立。烧碱触价完成和严格收破两条解释都在次晨重新产生候选，分别为09:04、09:09，均价格相容。铁矿09:03替代区候选要求另有许可，原空目标远端没有完成。玻璃与PVC正文补充了常规V+与特殊GAP的边界，当前研究策略不新增无V+自动保护分支。

[强侧完成与弱侧保护](evidence/PORTFOLIO_REPLAY.md#强侧完成与弱侧保护的跨品种对照)统一对照纯碱、玻璃、烧碱七个合约交易日。玻璃与烧碱各有入区却差1点的公布案例，4月纯碱有等价触远沿但无严格收破的价格路径。目标进度以含等价的远沿触及为首选近似，保护价带与反向V+单独验证。烧碱09:04与09:09均保留，下一轮优先对照有明确保护前像的同方向恢复信号与原仓退出许可。

[原方向恢复的时序](evidence/PORTFOLIO_REPLAY.md#原方向恢复的时序与原仓去留)对照焦煤、铁矿、烧碱和橡胶。烧碱14:08是远沿新跌破第一根，14:34有另一口径满足持续条件。铁矿午后始终在参考区下却仍显示双腿。焦煤曾披露破近沿后提前解锁，同窗没有触到远沿。先保留不同恢复许可的价带角色及确认顺序，原仓退出保持独立，下一轮优先找有明确退出原因及数量的案例。

[原方向止盈与重新参与](evidence/PORTFOLIO_REPLAY.md#纯碱的原方向止盈与重新参与)补得SA2601因反向VPLUS自动止盈原多的自述，具体版本和数量仍缺。作者另给原方向再参与的两步强侧许可，本地后一个交易日未触第二步近沿。玻璃与PVC分别保留止盈陈述、软件回报和条件性仓位替换。按此证据可设计独立退出及再参与候选，下一轮用九品种同窗比较。

[菜油同合约的暂锁与止盈](evidence/PORTFOLIO_REPLAY.md#菜油同合约的暂锁与止盈)新增明确4.0.5的止盈复盘。OI2609在8月10日交易日没有达到披露目标的远沿10209，作者仍报告止盈。对照6月4日同合约的暂锁，两个窗口都有参照位之后的新空向几何，当前研究不能用形态本身决定退出或保护。保留目标、保护及待核的区内受阻退出各自的用途，实际止盈时点和手数为空。

[棉花的目标未完成与两档保护](evidence/PORTFOLIO_RECONSTRUCTION.md#棉花的目标未完成与两档保护)核对两条盘中说明。5月6日可上调的保护区先出现相容的5→1确认，常规保护区首次触及与5→5确认同刻，等完整触区后新形态则更晚。候选还须读取明确选定的价带和确认顺序，目标进度独立记录。5月原文只把4.0.5作为做法建议，可评分作者动作0。

[白银的双档站稳与反向短线门槛](evidence/PORTFOLIO_RECONSTRUCTION.md#白银的双档站稳与反向短线门槛)新增明确4.0.5的盘中结构。区外开始与要求新穿越在发表当日有不同结果。次夜两路经过重置后汇合到同一双档链，之后才有收越M门槛的完成K。原空防护、双档破位后的回补及反向短线各自保留条件，原版站稳口径和真实动作未知。

[区外重开与同一计划下的破位继承](evidence/PORTFOLIO_REPLAY.md#区外重开与同一计划下的破位继承)用铁矿、烧碱带仓样本检查中间口径。铁矿夜盘21:18与21:20只在允许区外起步，或假设继续使用上篇旧计划的远沿穿越时出现；按当晚新篇单独起算没有带穿越依据的候选。夜图缺多腿，仍不能判定真实撤腿。烧碱午后三条规则汇合，原基线保留。

[两套夜盘表的铁矿报价与撤腿约束](evidence/I2701_OCT_CASE.md#两套夜盘表的铁矿报价与撤腿约束)独立复核4.0.5和5.0两张夜图。4.0.5表尾不含铁矿多腿，两图开均及隐含报价不同。4.0.5七个合约的最小报价标签跨度为5分钟，对应21:18、21:20及21:21三条撤腿候选仍均相容。账户范围和实际回报待证。

[九品种持仓管理研究变体](evidence/PORTFOLIO_REPLAY.md#九品种持仓管理研究变体)已实现并同窗复算。固定演练由40次清仓变20次，出现1次撤保护恢复，退出后新计划进入由33变16次。23个可见方向在冻结版和管理变体中分别有1、9个同向相容。烧碱与菜油仍有期末锁定，铁矿午盘及收盘仍不相容。下一轮先用明确双腿前像及逐案作者价带检验恢复许可，避免用持有时间延长掩盖旧腿身份差异。

[烧碱午盘至夜盘连续对照](evidence/SH2701_OCT_CASE.md#27日午盘锁定至夜盘再保护)使用同一个双腿前像。5分钟确认仍无下午恢复；1分钟在旧价带有候选。夜盘只有1分钟在到保护区之前出现多向结构，若它能从21:21延续至21:29首次入区，才有一条可同时解释下午撤保护、夜盘重新保护及夜图开均的近似路径。信号适用距离、有效期及账户连续性未知，暂未纳入九品种默认规则。

[十个保护窗口的信号存续对照](evidence/PORTFOLIO_REPLAY.md#前置保护信号能否保留至首次入区)将烧碱的前置候选与橡胶、菜油等交叉检验。橡胶首夜两组候选、烧碱次夜一组可持续到首次触区且后续价格相容。橡胶首夜还可用单根开盘pinbar作区内确认，两条解释并存。只有四个截图窗口能由几种口径之一解释显示均价，优先补纯碱和烧碱首夜的缺失保护信号。

[首夜纯碱与烧碱阶段及手数限制](evidence/PORTFOLIO_REPLAY.md#首夜纯碱与烧碱的保护阶段和手数边界)排除了两品种共用「等远沿收破才启动整腿」的解释。纯碱至少5手须早于21:13的远沿收破可知时点，烧碱首分钟最多13手且至少2手需要22:07起的价格。新归档SA2601作者锁定自述时所指旧目标区未被本地行情触及。实际V+、保护许可和分批方式均待证。

[同一持仓的不同保护区](evidence/PORTFOLIO_REPLAY.md#同一持仓可以选择不同保护区)比较菜油和纯碱的提前／延后选择，并以白糖作方法对照。已有的价带解析器可以处理显式选择、未选及同刻冲突。纯碱开窗已在两档之外，保留为价格位置。白糖下档只有风险边界依据。原版自动选档及实际信号时点均未知。

[带仓选档回放](evidence/PORTFOLIO_REPLAY.md#选档后的带仓锁定恢复和退出)用固定旧仓、行情及退出输入验证独立研究版本。菜油早档可模拟锁定和恢复，晚档、未选和冲突不锁。纯碱两口径均无保护证据。换档与明确退出到达时，待确认保护建议的到期时点稳定。

[焦煤原向关键K与恢复价边界](evidence/JM2601_RECOVERY_CHAIN.md#11-原向关键k与恢复价边界)冻结了单独研究版本，在三个JM2601交易日比较同向关键K、加一次收盘越界及加新越界后连续两根收盘。11月27日若要求1072和5分钟确认同时满足，没有恢复候选。用5分钟形态配1分钟确认，近沿候选为09:16，远沿全天上午未到。11月28日沿用旧区会得到不同候选时间，当日计划正文仍缺。12月1日开窗后原空区只触上沿，和反向抓多M分别处理。

[先破位与确认时仍越界](evidence/PORTFOLIO_REPLAY.md#先破位与确认时仍越界)复核焦煤、烧碱、铁矿、橡胶八个实月合约交易日。11月27日焦煤11:10的5分钟候选只有允许保留早先破位跨过休市才成立。11月28日旧价带能分辨先破后收回与确认仍在区外。铁矿午后在区外但无新穿越或同向形态，持续双腿不能区分两种带信号解释。

[烧碱今仓复读与保护腿更换](evidence/SH2701_OCT_CASE.md#夜盘今仓复读与保护腿更换)在10月27日夜盘原图确认多腿今仓、今可用均为20。若同一账户且今仓按实际交易日计算，则午盘的20手保护多腿在夜图中留存0手，夜盘20手来自新交易日。三张图的原空字段相同。只按开均时，最低更换只有1至2手。已核四份当日软件回报均未见烧碱卖平；14:08回报为玻璃买平。

[27日夜盘三条今仓多腿](evidence/PORTFOLIO_EXPOSURE_STUDY.md#27日夜盘三条今仓多腿的共同窗口)用同图菜油、橡胶、烧碱复算开均价。唯一共同相容分钟为22:01–22:02，三条腿也均有分开形成的价格路径。橡胶、烧碱原计划各有多V+保护范围，菜油计划给盘整分水岭。

[菜油分水岭前的夜盘多腿](evidence/PORTFOLIO_RECONSTRUCTION.md#oi2701-分水岭前的夜盘多腿)按开均10224.0复算，40手中至少5手早于首次触区分钟，若等收进分水岭才开始则至少10手须更早。两条1分钟形态在触区前出现，行情容许在其后形成整条腿。补得同一合约9月16日提前寻找保护信号的作者原文，具体系统和10月27日多腿用途仍未知。

[菜油抓M、趋势持有与旧仓保护](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油抓-m趋势持有与旧仓保护)补得四份作者原文。4.0.5在复杂盘整可先做短线，作者明确要求趋势出现且试错成功再持有。七个交易日对照将回分水岭、价带进度、走势描述和持仓许可分别记录。下一步用焦煤和烧碱补出短线转趋势持有的独立条件重放。

[菜油、焦煤与烧碱的短线转持有](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油焦煤与烧碱的短线转持有)已完成九窗条件重放。焦煤空方三档远沿都到达时，4.0.5尾盘另转短线；第三档1196.5没有严格收破，当次M方向仍未知。烧碱多向过极端M后仍按短线处理，原空恢复另判；另一天两档都收破，4.0.5仍等待回补。趋势描述、同一次试错成功及当前仓位角色分开。下一步追焦煤5月20日更早的有效VPLUS及尾盘反向任务证据。

[同方向节点与趋势持有的条件](evidence/PORTFOLIO_RECONSTRUCTION.md#同方向节点与趋势持有的条件)进一步排除了把多空各一档合计为强循环、以及把第二档仅入区当成完成的解释。焦煤正例的两档首次达远沿跨夜盘和日盘。已有明确4.0.5的烧碱对照仍等待回补，现有证据只约束路径进度，转持有继续不可判定。

[试错成败与仓位角色](evidence/PORTFOLIO_RECONSTRUCTION.md#试错成败与仓位角色)补核多晶硅反弹未达到趋势试错门槛、棉花4.0.5同日强侧未完成与弱侧收破周期分歧、生猪反弹持有计划、PVC目标完成后仍等待退出。把任务达成、保护或结束、原仓接管分别核证。本批仍无可评分的同账户4.0.5仓位接管。

[同一试错转趋势管理、空仓回补与解锁](evidence/PORTFOLIO_RECONSTRUCTION.md#同一试错转趋势管理空仓回补与解锁)增加了独立的条件研究入口。试错转为趋势管理仅改变该笔仓位的用途，数量、方向与试错身份均保留。回补从空仓开始并创建新尝试；解锁则保留原方向任务，撤掉保护腿。焦煤与烧碱的三条路径均可复算，试错转持有仍缺作者的同笔证据。

[焦煤5月20日尾盘多腿](evidence/JM2609_MAY_CASE.md#7-5月20日尾盘抓m与多20手的价格约束)用开均1206.00约束多20手的形成时间。13:53收上1210.5后才开始从零建腿不可行，至少7手需要在较早窗口。当日13:52有1分钟多向近似，是否解释整腿取决于相交分钟内的可用价。次日仍见同开均且今仓0，与前一交易日多腿留存相容；账户及旧空退出顺序未知。早期VPLUS未找到，后续优先检查有盘中原图的交叉案例。

[玻璃和橡胶跨品种确认时序](evidence/FG_SA_PAIR_CASE.md#玻璃与橡胶的保护突破与m时序)新增三个整腿的整数价格约束。玻璃13:31收过836后无法从零形成整腿，至少10手需要更早价格。两次橡胶均在M首触前即有等量双腿。首夜的保护远沿收破晚于发帖，次夜的远沿收破仍可解释整腿。保护和抓M继续采用独立许可，触发作者信号仍待取证。

[橡胶两夜的报价窗口与保护区外价格](evidence/PORTFOLIO_REPLAY.md#橡胶两夜的报价窗口与保护区外价格)用本地行情交叉核对11个形态候选。若整腿从候选后建立，22日至少17手需要低于保护区下沿，27日全20手只可取价在保护区上方。同屏全报价没有共同分钟，分时匹配最短分钟结束时间差分别为1和5分钟。逐报价前缀排除首夜21:37以三条候选形成整腿的解释，22:07–22:09仍均相容；次夜仅按时间排除过早候选。真实截图时刻和信号仍未知。

[橡胶次日多腿均价变化的手数下界](evidence/PORTFOLIO_REPLAY.md#橡胶次日多腿均价变化的手数下界)由10月23日补发图推得橡胶行报价19790，最早对应13:31。假设其与前夜4.0.5图属于同一账户，20手至少有6手更换，至少2手需要首次触M之前的价格。前后同手数不足以表示原腿原样保留。混合系统帖逐行版本仍缺。

[菜油开盘解锁与焦煤难度对照](evidence/PORTFOLIO_REPLAY.md#开盘-ebar-与解锁许可)补入菜油5月29日的4.0.5条件节选。本地夜盘低点9838，节选所述9833首见于日盘首根分钟。菜油首个1分钟多向pinbar候选09:02，严格外包最早09:06。同样有开盘加速描述的焦煤当次放弃M机会。现有证据支持把开盘结构、旧仓恢复和新短线许可分开，ebar公式与动作时点仍未知。

[九品种环境对照](evidence/PORTFOLIO_RECONSTRUCTION.md#九品种环境分类与盘后计划对照)用六篇VPLUS复算三晚。19个明确盘整或空头案例，夜盘首次检查相容12个，六次均相容2个，17个发生局部分类切换。PTA三次停模单列。保留计划环境与局部关键K背景的独立身份，原版动态切换规则仍待核。

[橡胶与玻璃的强侧许可](evidence/PORTFOLIO_RECONSTRUCTION.md#橡胶与玻璃的强侧许可及收盘状态)复算两个合约的连续计划。橡胶26日触远沿但无收破，27日持续收破且盘后恢复空头趋势。玻璃27日曾连续收破，日收已撤回，盘后仍写盘整。橡胶第二档旧目标已报告完成，本地曾触远沿且无分钟严格收过。状态保持和目标兑现分开验证，盘中切换仍缺作者时点。

[铁矿持续破位反例](evidence/I2701_OCT_CASE.md#持续破位反例与目标进度)显示27日收尾1／5／15分钟仍连续收破旧恢复区，作者却判盘整，并指出空向目标仅触及未完成。单独用持续收破无法解释跨品种状态。叠加旧目标到达后，六个开发合约日的盘后分类相容，第一档及全部档位目前仅能区分研究时点。原版状态时点和必要条件待证。

[所选路径、强势循环与趋势延伸](evidence/I2701_OCT_CASE.md#所选路径强势循环与趋势延伸)补了三条独立作者原文，复算铁矿两例、纯碱一例与PVC更新。铁矿明确把选中路径节点完成与新增延伸分为两步；单一已披露节点在另一案中仍不足以升级。压制、目标到达和路径成员分别保留。补证方向是取得同一案例发布前后的计划修订及明确趋势切换时点。

[铁矿延伸区发布时间约束与焦煤特别强档](evidence/I2701_OCT_CASE.md#延伸区发布时间上界与焦煤的特别强档)给出全K线口径下各周期的条件上界。铁矿原始计划时间仍未找到。焦煤作者在特别强档差0.5点的案例中仍写到4.0.5趋势跟踪；该条件意向保留为外部文字证据。

[玻璃两条4.0.5锁定证据](evidence/FG_SA_PAIR_CASE.md#玻璃-2118-锁定自述与两种确认时钟)补得6月12日21:18的09玻璃相关已锁定自述。FG2609窄窗内只有21:17的5→1候选，晚间汇总前另有22:04与22:05。7月8日虽触957–960并越过，四种近似均无候选。锁定计划、信号和仓位变化仍需用同一事件链验证。

[焦煤与橡胶的分版本应对](evidence/PORTFOLIO_EXPOSURE_STUDY.md#焦煤与橡胶的分版本锁定和止盈)补到两篇4.0.5锁定与5.0止盈的独立自述。焦煤旧保护区夜盘未再触及，09:36新计划只从发帖后核对。橡胶的回调测试区未登记为锁定触发区。6月12日玻璃两系统归属仍保持未知。

[双腿快照后的三品种分支](evidence/COUNTER_M_STUDY.md#双腿快照后的三品种分支)用铁矿、橡胶、烧碱的可见等量仓做条件重放。铁矿夜盘空向确认早于目标近沿严格收破，烧碱次日空向近沿有新穿越后确认。橡胶1分钟候选在M近沿连续时为09:07、远沿连续时为10:40，若要求段内新穿越则近沿推迟到14:41、远沿无候选。保留双腿、恢复原方向及反向短线分别验证；作者实际分支仍未知。

[橡胶触M与换腿先后](evidence/PORTFOLIO_REPLAY.md#橡胶触-m形态确认和换腿的先后约束)使用10月22日夜盘和23日午后两张20手多腿图。13:31首次触M、13:33宽口径1分钟确认，均无法解释其后从零建立整条20手。允许旧多延续时，部分换手可以发生于候选之后；更换已全部发生于此前也相容。10:09保护远沿1分钟候选可容纳整腿，11:18更慢候选已不能。后图账户与版本仍待核。

[焦煤保护腿、抓M与下一夜新空](evidence/COUNTER_M_STUDY.md#焦煤已见保护腿日盘抓m和夜盘新空)复算10月22日夜盘至23日22:07。首图多20至少4手来自首次触M前的价格；两张日盘多腿开均相同，相比首图在同账户假设下至少更换5手。夜盘空20都标今仓且开均改变，须独立研究新空的形成，不能仅按撤多恢复原空处理。实际平仓、信号和账户顺序仍待证。

[玻璃和纯碱休市前后的留存与新仓](evidence/FG_SA_PAIR_CASE.md#23日早盘前后的留存与重新建仓)用同批持仓复算。玻璃早盘至收盘空腿可条件全留，前夜到早盘空腿存在今仓与开均矛盾；多腿单侧若把所有更换放在保护远沿之后，需保留12–18手旧多。纯碱早盘空20都是今仓，前夜重建和早盘重建均在价格包络内。两品种的退出及保护许可保持独立。

[PTA缺新区间期间的多34手](evidence/V_TA_CASE.md#暂停发布新区间时的pta新多34手)核对10月23日夜盘。开均6548.0的完整多腿可与首分钟补缺、21:09的1分钟候选相容，21:31与21:35的较慢信号已不足以解释全量开始。23:07汇总的同屏六价共同对齐23:00收盘，34手保留为单次已见状态，实际交易许可与复模仍未知。

[三品种开盘价位与确认时钟](evidence/COUNTER_M_STUDY.md#三品种开盘价位与确认时钟)横向对照四个今仓与一个跳过机会。纯碱多腿对应的当夜开在957之外且始终未回触；另一晚纯碱空腿在21:45有15分钟近似确认，早于21:58触957。焦煤9月9日即使符合先到价再形成新候选，盘后仍明确说跳过。价格背景、原版信号与参与许可分开保存。

[九品种开盘分支接续重放](evidence/PORTFOLIO_REPLAY.md#九品种开盘分支接续重放)在原基线比较八组时钟。无显式测试许可时开盘分支没有状态变化。早开仓后的代理管理仍会过早清掉焦煤及纯碱部分方向腿，三张共同报价图的23条可见方向均未增加相容数。

[固定开盘入场后的提前清仓](evidence/PORTFOLIO_REPLAY.md#固定开盘入场后的提前清仓)逐项复算五条模拟路径。盘整目标移除后，焦煤空与纯碱多仍会被局部环境反转提前清掉。纯碱10月26日空与PTA多分别能区分局部环境退出和到期退出。

[公开空向目标与新反向关键K的先后](evidence/PORTFOLIO_REPLAY.md#公开空向目标与新反向关键k的先后)确认23日焦煤与26日纯碱在代理清仓时尚未到公开首档。26日焦煤对照中，目标远沿1375在参考入场前已突破，入场后已处区外与实际重新触线分别给出21:15与22:04的最早反向候选。

[锁定与止盈的同品种分版本对照](evidence/PORTFOLIO_EXPOSURE_STUDY.md#锁定与止盈的同品种分版本对照)复核五个案例。4.0.5在菜油强侧新建模未完成时已有暂锁自述；玻璃明确止盈一次，四套近似都未在对应交易日观测到多向结构。区间用途、系统版本、实际止盈手数分别登记。

[止盈前后持仓表的覆盖与数量约束](evidence/PORTFOLIO_EXPOSURE_STUDY.md#止盈前后持仓表的覆盖与数量约束)复核七张表。26日午盘六价只在11:30全部匹配收盘，早盘PVC单行和夜盘PVC单行各有一组候选报价。同账户且完整展示时，早图旧多40到午盘已退出，夜图新多40到23:00又已退出。玻璃和纯碱也各有空20到不显示的约束。

[PVC 白天旧多止盈的候选时钟](evidence/V_TA_CASE.md#pvc-白天旧多止盈的候选时钟)用14组报价比较10:50与11:12。前夜已经完成第三档，白天重触后再取新形态把首个可覆盖全部报价的确认推迟到11:12。旧保护区未触，首次严格收低于抵抗近沿5115发生在13:38。

[玻璃止盈反例与随后回补时钟](evidence/FG_SA_PAIR_CASE.md#玻璃止盈反例与随后回补时钟)确认玻璃9月14日止盈前四种反向形态均未出现。其后六个窗口未回弱侧极端M旧带，14日夜盘21:52有新跌破日低后的同向形态，确认价已回日低上方。要求确认时仍在其下，最早候选为次日11:20。

[原趋势仓与反向M短线的分任务重放](evidence/COUNTER_M_STUDY.md#原趋势仓与反向m短线的分任务重放)用烧碱、焦煤和菜油区分原仓保护、旧仓恢复、M短线退出。烧碱单位演练退出M多1后仍保留锁定多1空1。后续用连续持仓或成交记录区分另开短线与保护腿转用；实际动作及配仓仍未知。

[焦煤五月空腿连续性](evidence/JM2609_MAY_CASE.md#8-保护区的较早公开记录与午后空腿延续)补得5月19日公开保护参考。5月21日午盘与收盘均列空20、今20、开均1215.88，午后最高1215。同账户且同期时至少保留午盘空2手；观察不到前一交易日旧空直接沿用，也无法判定午盘空腿何时改作趋势空。

[菜油十月原空腿延续](evidence/PORTFOLIO_RECONSTRUCTION.md#oi2701-原空腿延续到等量双持)对照五张持仓表。同一账户及报价同期时，夜盘双腿中的空40至少28手来自26日首图，27日收盘空40可整腿跨交易日延续，另多40来自次交易日。附图与行情限定手数，后续腿用途仍待证。

[菜油两条同秒报单的归属](evidence/PORTFOLIO_RECONSTRUCTION.md#菜油两条同秒报单与405空腿的价格约束)将五张软件图去重为同一卖开和卖平。若日期按首帖当晚处理，21:05:52在首次触分水岭的分钟内。该分钟最多解释4.0.5封面空40中的4手，至少27手需要更晚价格，卖平数量与策略归属仍未知。

[目标兑现与趋势接续](evidence/PORTFOLIO_RECONSTRUCTION.md#目标走到远沿与趋势接续分开验证)用菜油、橡胶、铁矿对照七个已见目标，其中六例有明确标签。到远沿6例相符，近沿误判2例，严格收过远沿漏掉1例。将到远沿仅作为目标进度候选，独立保留趋势恢复条件。橡胶6月23日明确提到4.0.5在目标未完成和盘整时抓M，实际动作时点仍未披露。

[同计划恢复区与目标逐分钟重放](evidence/PORTFOLIO_RECONSTRUCTION.md#同一计划的恢复区与后续目标逐分钟重放)已实现独立研究候选。菜油同文的站稳或压制都早于首档，且该日双方目标均未触。说明价格许可可先于目标，目标进度可供后续趋势条件参考。铁矿、玻璃和橡胶复现旧研究结果；缺作者动能或V+时，仍无动作结论。

[恢复条件撤回后的关键K对照](evidence/PORTFOLIO_RECONSTRUCTION.md#恢复条件撤回后的关键k对照)比较五条路径的46个形态候选，要求母K也完整在发帖后时剩43个。确认时仍有当前恢复的18个，能追溯至确认K开始前的15个，至形态K开始前的11个。菜油多向两种口径下均无当前恢复，09:23再越远沿时仍不能使用前一轮条件。菜油空向两种严格时钟给出2和0。原版确认身份仍待证。

[九品种恢复时钟对照](evidence/PORTFOLIO_REPLAY.md#九品种恢复时钟对照)将确认前、形态前两种顺序作为独立研究版本运行。两者在2,484根5分钟线均保留唯一一次PTA模拟恢复，逐合约及组合动作一致；构造路径可区分两种时钟。该批没有足以选定顺序的作者动作。

[从可见双腿起算的恢复时钟](evidence/PORTFOLIO_REPLAY.md#从可见双腿起算的恢复时钟)引入铁矿、烧碱的午盘及收盘持仓。铁矿夜盘必须区分开盘已在价外与段内新穿越。烧碱14:08只在1516近沿达到两根，1511远沿到14:34才满足当前两根加新形态。三窗仍不能区分形态前及确认前时钟，后图缺腿仍按未知处理。

[27日收盘到夜盘的原腿留存](evidence/PORTFOLIO_EXPOSURE_STUDY.md#27日收盘到夜盘的原腿留存)用今仓字段对账六个品种。以同账户、日收盘完整且今仓按交易日计算为前提，橡胶、烧碱和铁矿三条旧空从午盘留存到夜盘，六条夜盘昨仓腿均继承日收盘。烧碱夜盘今仓多20属新保护腿情景。候选间两条归档详情分别为股指和纸浆，已见图片无法分辨撤多是在14:08还是14:34。 [烧碱候选窗口](evidence/SH2701_OCT_CASE.md#两个恢复候选之间的来源覆盖)

[铁矿日盘同开均换腿与夜盘时钟](evidence/I2701_OCT_CASE.md#日盘同开均换腿与夜盘撤保护的条件时钟)显示相同的多16、开均663.34仍容许午后全部更换。只有所有新开多腿都晚至14:54之后时，才要求保留至少1手午盘旧多。夜图的六品种部分报价锚22:10无法在21:18、21:20和21:21三种候选时钟中择一。多腿未显示，撤腿事实仍未知。

[菜油与烧碱的价带变更](evidence/PORTFOLIO_REPLAY.md#菜油与烧碱的保护价带变更时序)把不同价带、新旧同价候选和未给新价的重评分开复算。菜油4月自动沿用旧目标会出现原研究新区没有的区内几何确认。烧碱早盘报告锁定时，旧区在重评后未再触及，新区则到当晚前才公布。当前稿按发帖时钟回看，实际历史版本和锁定许可仍未验证。

[烧碱七月盘整等待和空仓保护](evidence/SH2701_OCT_CASE.md#sh2609-七月盘整等待和空仓保护)补了七篇独立详情并复算九个交易日。7月21日在分水岭下方有持续段和双周期候选，作者仍判断盘整，该段无新穿越。7月24日两档曾兑现，午后候选只维持在第一档下方，作者明确说4.0.5继续等待。7月31日已有空趋势仍可因动能差限制新增敞口，并保留4.0.5的锁定应对。价带进度、跟随许可与持仓保护分别判定。

[公开计划的恢复参考与盘中换档](evidence/PORTFOLIO_REPLAY.md#公开计划的恢复参考与盘中换档)新增菜油上午已解锁的作者自述，以及橡胶、烧碱、PTA三个2025实月合约的行情对照。橡胶恢复近沿与远沿给出不同时钟且均早于强侧远目标，烧碱明确破位后还需压制，PTA自动化交易期间作者公开补充价带并把已完成目标转作保护。四条正文的系统子版本均未明确，原版动作仍待绑定。

[PVC 4.0.5未解锁与锁定，PTA双系统退出](evidence/V_TA_CASE.md#pvc-405未解锁与锁定pta双系统退出)新增五篇出处、六个实月交易日。PVC 4月27日满足近沿的同段新穿越加近似形态，作者仍报告4.0.5未解锁；5月22日空向目标未满而4.0.5报告已锁。PTA 6月18日仅确认5.0止盈及两个系统暂停空头，2025年TA2601自动化子版本仍未知。

## 2026-11-24 作者行为近似研究

本文当前实施与复算入口为[作者行为研究交付](AUTHOR_BEHAVIOR_STUDY.md)。`lms-near405-author-study-v1`支持作者区域和独立生成两种回放，差异报告与外部条件、单位动作演练分开。默认保留关键K解锁方案，连续两根收盘的站稳解释仅作为单项试验。两案没有可准入的4.0.5作者信号，匹配率为空。下文各日期章节保留原批次事实；其中已被后续研究解决的历史下一步不再作为待办。

## 2026-10-29完整近似候选 lms-near405-v1

用户已授权补全未知规则；[完整策略说明与验证](NEAR405_V1.md)现已交付，包含价格环境/区域、关键K、首次进入、持有、保护、恢复、退出和有上限的失败回补。候选核心完成，人工确认后才推进研究状态。旧原版研究、关键K/建议/确认版本及冻结资产保持独立；作者私有公式未恢复不阻塞本候选完成。

A/B/C真实开发样本共849根，默认人工模式建议6/10/3、确认和转换均0；明确TEST_FIXTURE演示分别6/20/6次研究转换。真实样本未覆盖锁定/恢复/回补，这些由合成完整路径验证。无收益、OOS、Paper或实盘结论；UI宿主限制单列，核心/CLI交付不再等新原文或UI许可。

## 2026-10-29人工确认连续回放

新流程 `lms-confirmed-replay-v1` 已实现核心、离线确认草稿及可恢复回放，规则是本项目新增研究假设。无ACCEPT不推进；下一completed输入Bar可用即过期，同刻过期优先；状态在known_at生效，不能回填形态K。确认记录精确绑定建议和当前状态，空仓不开仓、保护不反手、原方向不变。旧静态预览与历史产物保持冻结。

[任务与实际验证](CONFIRMED_REPLAY_TASK_20261029.md)包含CLI用法边界、样本统计及独立Review。最终本地报告在仓库`output/lms-confirmed-final-verified-20261029/`：A138/B573/C138根，用户确认均0、转换均0；独立fixture演示不计人工市场操作。API环境158 passed、1 skipped，渲染另以系统Python验证。页面实际点击受宿主file协议限制尚未验，保留PARTIAL / EXTERNAL_GATE_PENDING，不将CLI通过表述为浏览器闭环。

下一项为[首次入场与退出的独立候选合同](REMAINING_RULES.md)，不自动挑选MA/ATR、止盈、仓位、执行或OOS规则。Fill与收益保持null。

## 2026-10-29保护与恢复：显式近似建议层

[打开四个状态前像的建议预览](evidence/protection-proposals-jm2509-20261029/index.html) · [全部评估CSV](evidence/protection-proposals-jm2509-20261029/proposals.csv) · [规则、输入与指纹JSON](evidence/protection-proposals-jm2509-20261029/report.json)。本轮先完成两种恢复模式共用的建议层：只输出建议，研究状态由外部明确给定，**不自动应用建议**。用户已选择“先输出保护/恢复建议，人工确认后才改变研究状态”。连续确认流程使用独立身份 `lms-confirmed-replay-v1`，不是作者原规则；无用户确认时仍不推进。实施与验证检查点见 [本轮任务](CONFIRMED_REPLAY_TASK_20261029.md)，完整策略缺口见 [剩余规则矩阵](REMAINING_RULES.md)。

新身份`lms-protection-proposal-v1`，底层形态仍为`lms-keybar-approx-v1`；不修改原版4.0.5工具、旧inspired候选、关键K公式或结构解释版本。E41只支持等量双腿锁定、平反向腿恢复的动作语义；F05/F06保留作者手动处理的线索，不能推广为所有年份/品种。以下触发、时序和前像约束均为本候选补全假设，不是原作者完整规则。

### 规则与优先级

1. 输入`ResearchState`只允许单位研究腿0/1、显式原方向LONG/SHORT、状态生效`since`及获知`known_at`。单向腿须与原方向一致，双腿状态必须保留原方向；时间须带时区且known_at≥since。单位1不是实盘手数，不引入账户、保证金、成本或Fill。
2. 沿用已完成5m形态。只考虑**紧随形态K的下一输入Bar**收盘严格越过其高/低：ibar按突破方向；pinbar必须突破方向与形态方向一致。收盘等价、仅影线越过和反向突破pinbar均不确认该pinbar。若同一K同时为ibar和pinbar，各自列确认依据，不把未确认pinbar作为ibar的隐藏否决。
3. 先验证物理合约、完整Bar/Frame身份与时间顺序。`as_of`必须严格晚于确认Bar收盘，且输入状态在as_of之前已知；形态K收盘必须严格晚于state.since，否则返回不可用/旧信号，不建议动作。
4. 空仓不建议开仓。单向状态遇原方向确认保持；遇反向确认只建议LOCK，假设后像为等量双腿。锁定状态遇反向确认继续等待；只有新形成的原方向确认才建议UNLOCK_LONG/UNLOCK_SHORT，假设平掉反向单位腿。保护不反手，不另做抓M，不引入自动清仓或收益规则。
5. 每次最多一条建议，建议ID绑定策略版本、精确状态指纹和Bar身份；as_of后移但状态/Bar相同，ID不变。`requires_human_confirmation=true`，`executable=false`；假设后像仅供阅读，函数从不改变输入Position。没有接受建议接口，也没有伪造人工确认；后续研究必须显式传入新的状态前像。

实现入口`guiyi_quant.lms_protection_proposals.ResearchState/recommend`，离线预览`scripts/research/lms_protection_proposal_replay.py`。原有Position/Action仅用于校验假设转换是否合法，不生成订单、成交或已执行持仓。

### 冻结首案的含义

仍使用原138根JM2509 5m及同一输入SHA256。分别固定单向多、单向空、已锁原多、已锁原空四个独立前像，统一人为设置在冻结窗口开始前1微秒。每个前像检查原27条后续观察，共108项独立评估；建议数依次为5/10/10/5。**不是30次发生的交易，也不是连续30次状态转换**；每条建议未被应用，下一行仍使用同一初始前像。

评估时间人为取确认Bar收盘后1微秒，只为表达strict-after研究可读性，不是作者时刻或实际执行时刻。锁定前像也是假设输入，不从持仓图/均价反推。页面、CSV和JSON都保留before、假设after、依据、状态指纹和确认要求；作者动作匹配率、Fill和收益为null。底层形态图不加“已成交”标记。

```sh
MPLCONFIGDIR=/tmp/lms-protection-mpl PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=packages/quant-core:scripts/research python3 scripts/research/lms_protection_proposal_replay.py --input output/lms405-jm2509-july22-20261017/market-read-authorized/JM2509_2025-07-21_2025-07-22_5m.csv --output /tmp/lms-protection-proposals-review
```

输出目录必须不存在，校验与渲染完成后独占创建；写盘失败可能留下新部分目录，完整JSON最后写，失败目录不得视为成功。没有下载/修复行情、HTTP、数据库、Runtime、通知或Broker改动。旧产物原样冻结。

### 验证

新增核心与预览测试均先观察缺模块失败，再实现通过。覆盖多空保护/原向恢复、不反手/不自动开仓、等价/仅影线、pinbar方向及重叠ibar、strict-after/状态获知/旧信号、重复建议ID、非法单位/原方向/合约、伪造Frame、静态前像不推进、前缀一致、篡改输入和拒覆盖。最终LMS回归 **127 passed, 1 skipped in 1.61s**（本轮新增22项；API虚拟环境缺matplotlib的旧渲染项另用系统python3实际运行1 passed）。相关ruff通过，两个新进程真实渲染的4产物逐字节一致，底层SVG与旧图一致；真实CLI拒覆盖返回2、原字节不变。独立公式/时序Review无Confirmed Issue或阻断风险，新增21项独立通过，JSON/HTML重建一致；主代理再补多日Bar日期显示回归，先失败后通过，并补全127项回归。正常Chrome已目视检查规则、前像和建议表，后续显示修正仅补全形态K日期。旧证据、旧核心和旧回放输入/产物哈希不变；来源库、secret和最终cached diff检查通过。

唯一下一步：在用户确定恢复模式后，补对应的连续研究状态回放；仍不进入Paper、Broker或真实执行。


## 2026-10-29结构图解解释：已接入本地回放

[打开新增结构解释页](evidence/keybar-structures-jm2509-20261029/index.html) · [解释与回放JSON](evidence/keybar-structures-jm2509-20261029/report.json)。本轮复用既有10条结构附件记录，按事件和结构类型合并为9组：两高一低5组、两低一高4组；KB16/H12与KB17/H10同事件合并，原来源及原图身份分别保留。没有新增微博检索或把旧图核验说成今日重新读网页。

页面新增两种结构的数量示意与9组来源解释卡：保护/恢复、持有/GAP延续、另做抓M、空间未满足以及跳过右侧参与分别叙述。示意中的H1/H2或L1/L2只是区分点，**不表达实际点序、相对高度、选点窗口或完成阈值**，不叠加到本地K线上。各卡保留合约、周期与版本原文身份；N04左/右侧转录差异继续显示。没有把同图出现的GAP、pinbar、ibar、跨品种背景变成统一AND条件。

解释身份`lms-structure-explanation-v1`；报告升级为`lms-keybar-report-v2`，核心公式身份仍为`lms-keybar-approx-v1`。实现为`scripts/research/lms_structure_explanations.py`对既有准入表的只读投影，解说以既有sample_id关联，不另建来源库。输入准入表SHA256固定为`0be665b006c0e5bc2fedc0440ab323bc4c9f559d3e512d0e64e1c49e3a6ce2b0`；漂移即失败，不静默重标。JSON保存解释版本、来源表哈希及解说模块代码指纹。

每组`selection_formula/completion_formula/local_bar_end/trading_permission=null`，`executable=false`；9组是解释案例数，不是自动检测信号数。原作者可对齐Bar样本与准确率仍为0/null。原138根形态、27条后续观察、21/5/2形态计数和旧几何审计保持一致；旧HTML/CSV/JSON/SVG原样冻结，不覆盖。两高一低/两低一高的自动选点不属于本轮实现。

复用同一CLI，在不存在的新目录生成：

```sh
MPLCONFIGDIR=/tmp/lms-structure-mpl PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=packages/quant-core:scripts/research python3 scripts/research/lms_keybar_approx_replay.py --input output/lms405-jm2509-july22-20261017/market-read-authorized/JM2509_2025-07-21_2025-07-22_5m.csv --output /tmp/lms-keybar-structures-review
```

本轮新增测试先观察缺模块失败，再实现通过；覆盖10附件到9事件去重、来源漂移拒绝、语境/参与反例分离、示意不冒充检测、旧数值回放不变。本轮完整LMS回归 **105 passed, 1 skipped in 1.46s**；渲染项因API虚拟环境无matplotlib跳过，系统python3单独真实执行该项通过（1 passed）。相关ruff通过。独立Review无Confirmed Issue或阻断风险，复核9组来源语境、去重和未知边界，并实际重建JSON/HTML/SVG一致。主代理正常Chrome目视检查结构示意/9张卡片，实际展开KB16/KB17合并卡看到两个来源入口。新5文件重复生成逐字节一致，真实CLI拒覆盖且字节不变；旧图表及两张CSV与上轮一致，旧证据和核心哈希不变。来源库126条/91图片SHA256/900覆盖行验证通过；secret scan 0 findings，最终cached diff --check通过。只本地提交，不推送、不发布或切换Runtime。

唯一下一步：基于已固定ibar/pinbar及本页结构语境，制定保护与恢复的显式近似动作规则；新增规则必须用新候选身份，不能把本页人工解释卡直接当自动决策。


## 2026-10-29关键K近似复刻：可运行候选

用户已明确允许补全未知边界；现在新增独立身份 **`lms-keybar-approx-v1`**，不再以找齐原文作为实施前提。原版公式的C类证据不足结论保留；本候选的可运行不等于原版公式已恢复，`lms-inspired-v1`不修改。

[打开本地K线与逐Bar回放](evidence/keybar-approx-v1-jm2509-20261029/index.html) · [机器结果](evidence/keybar-approx-v1-jm2509-20261029/report.json) · [逐Bar CSV](evidence/keybar-approx-v1-jm2509-20261029/frames.csv) · [下一根独立观察](evidence/keybar-approx-v1-jm2509-20261029/observations.csv)。全段138根：21个ibar、5个下影pinbar、2个上影pinbar；形态可以重叠，这些不是交易数。没有优化阈值或寻找盈利参数。

### 本候选的唯一规则合同

- 输入为同一具体物理合约的completed **5m** Bar，必须有起止时间、合法Decimal OHLC、递增且不重叠。相邻指输入序列相邻；可跨已知休市间隔，不递归寻找母K。固定首案输入来自既有MDS冻结导出，不能用任意缺行CSV替换。核心不重新判断Session或行情质量。
- ibar：`H[t] < H[t-1]` 且 `L[t] > L[t-1]`；任何边界相等均不成立。首根无前K为null，不冒充已知负样本。这是本候选假设，不是作者完整定义。
- 实体=`abs(C-O)`，上影=`H-max(O,C)`，下影=`min(O,C)-L`。实体必须>0；下影≥3倍实体且上影≤实体为LONG形态，上影≥3倍实体且下影≤实体为SHORT形态；K色不限。I10只支持长影≥3倍实体的局部约束，零实体处理、另一影线限制、方向标签与适用方式均为本候选补全。LONG/SHORT为形态方向，不是订单或持仓。
- 形态`confirmed_at=bar.end`，不提前到盘中。各Frame只含当前及前K数据；没有有效期、替代信号、持仓状态或交易许可。
- 对每个有形态的Bar，另在**下一输入Bar收盘时**记录`C[next] > H[signal]`及`C[next] < L[signal]`；相等不算，影线穿越但收盘未越也不算。`observed_at=next.end`，不写回原Frame；同时穿越上下影线不代表两次成交或可知盘中先后。末根缺下一根时不制造观察。
- 两高一低、两低一高仅保留作者图注/空间解释，不自动选点；ebar、tbar、环境/区域生成、锁定/解锁、收益和自动执行不在本版。

### 实现、对照与运行

纯函数入口为`guiyi_quant.lms_keybar_approx.classify/observe_next/replay`；独立CLI为`scripts/research/lms_keybar_approx_replay.py`。Frame与后续Observation分流，批量与逐根、任意历史前缀一致。无HTTP、数据库或Runtime改动。

H06/H10局部几何可解释：本地09:10满足本候选ibar，09:15收盘低于其低点1026.5；**仅暂定视觉对应，不认定作者箭头就是09:10**。图顶1034.5与暂定本地峰1035差0.5，仍未解释。I10/J02/N03/N04缺可唯一定位的Bar或周期，无法逐根对齐；合格作者样本0、准确率null、Fill/收益null、executable=false。相似图与局部规则匹配不计为作者系统复刻成功。

以下命令只读原冻结输入，输出目录必须不存在。图表用matplotlib，当前系统`python3`已安装matplotlib 3.11.2；API虚拟环境无该渲染依赖，不向其安装。纯核心和JSON构建测试不依赖绘图库：

```sh
MPLCONFIGDIR=/tmp/lms-keybar-approx-mpl PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=packages/quant-core:scripts/research python3 scripts/research/lms_keybar_approx_replay.py --input output/lms405-jm2509-july22-20261017/market-read-authorized/JM2509_2025-07-21_2025-07-22_5m.csv --output /tmp/lms-keybar-approx-review
```

输入SHA256严格复用旧几何审计的`71c668cc3874cfdcb1c52b47c26615a89ed455977bfb5c80883a9e18b3cb91b3`，不允许换数据后沿用首案。输出HTML/SVG、两张CSV及JSON（带核心/CLI代码指纹），全部先校验/渲染，再独占创建新目录；已有目录拒绝覆盖。写盘异常可能留下新建部分目录；完整JSON最后写，失败目录不当成功，换新目录复算。不下载、不修复行情，无外部服务和后台任务。

### 本轮验收

核心及回放测试先因缺模块失败，再实现通过；精确边界、Decimal环境精度、双向收盘观察、前缀、批量/逐根一致、跨合约/时序拒绝、篡改输入及拒覆盖均已覆盖。最终API虚拟环境LMS回归 **100 passed, 1 skipped in 1.53s**（原74+新增26；另1项渲染测试因虚拟环境无matplotlib跳过），相关ruff通过。该渲染测试以系统python3独立实际运行 **1 passed in 0.60s**，因此必要渲染验证未缺失。独立公式/时序Review无Confirmed Issue及需本版修复风险，审查方独立100项通过，并复算JSON/CSV/HTML及SVG一致。主代理在正常Chrome打开本地HTML，目视检查全段/局部图、差异表，并实际展开138根明细表。两个新进程重建的5个产物逐字节一致；真实CLI拒覆盖返回2，5文件SHA256均未变。58个旧证据/实现/冻结输入哈希不变；来源库126记录/91图片哈希/900覆盖行检查通过。定向secret scan为0。暂存检查发现matplotlib原生SVG行尾空格，先新增真实渲染回归观察失败，再只清理渲染输出行尾；修正后渲染回归通过，SVG与此前相比仅行尾空格变化，数值与CSV不变；最终cached diff --check通过。无新增外部Gate；仅本地提交，不推送。旧输入、原图、冻结报告及旧策略保持字节不变（本规则汇总表/手册允许追加）。

唯一下一步：在这个已固定定义上扩展可核验图例和结构解释，逐项报告差异；不因某笔盈利重设公式。


## 2026-10-28关键K准入与识别

[关键K识别报告](evidence/KEYBAR_IDENTIFICATION_20261028.md)及[准入表](evidence/keybar-sample-admission-20261028.csv)：24附件记录中17行可作形态观察，重复事件合并后15组；可对齐及4.0.5验收样本均0。唯一选择JM 5m ibar，结论C：新增insidebar术语关联，包含字段、等号、确认、失效和配置仍缺；不新增信号计算器。复用旧价格审计结果一致，1034.5/1035差异保留。N04当前图“右侧”与旧摘要“左侧”差异单列，不覆盖旧记录。

## 2026-10-28目标日缺口跟进

[11日原文/信号图跟进](evidence/RU2609_AUG11_FOLLOWUP_20261028.md)：新增两份持仓披露与一份导航，午盘/收盘图可见RU多20，但无账号、截图时刻或信号周期，不能拼成真实解锁链。11日备选正文与带时间轴VPLUS图仍未定位，C结论维持；停止重复扩搜，待目标原始材料再核对。

## 2026-10-28第三阶段RU弱转强检查点

[RU2609定向结论](evidence/RU2609_STRENGTH_20261028.md)：C类证据不足。补到12日抵抗PA反向突破并站稳的局部必要条件，仍缺周期、站稳和VPLUS公式。11日旧双节点完成仅扩展目标，不证明解锁；本地最低16860未到作者所称完成区间下端16855，保留差异。新增9个详情URL、统一MDS只读1,035根；无新增策略计算器，合格信号/留出样本0，匹配率/成交/收益null，executable=false。

## 2026-10-28第二轮恢复决策检查点

[恢复决策报告](evidence/RECOVERY_DECISIONS_20261028.md)整理继续锁定、恢复原趋势、转向抓M、退出后回补四类，条件与反例见规则R01–R08。已识别局部必要条件、人工延迟和版本配置反例，仍无原版确定性恢复分支。SH发布前低1478与作者1475不符；全日低1477出现于午后，不能作为上午证据。新5项情景为4项不可判定、1项当时配置不允许，匹配率/成交/收益null，executable=false；旧冻结资产保留。

## 2026-10-28当前检查点

两案研究记录与外部条件评估已整理，原版4.0.5仍为部分还原研究工具。当前规则表逐行关联既有来源ID和URL，区分作者披露、证据候选、未知公式与研究安全约束；不修改lms-inspired-v1。新鲜验证、访问边界、两案时间表及唯一下一项见[两案研究闭环](evidence/TWO_CASE_RESEARCH_20261028.md)。

JM冻结1m哈希复算1,035根；SH统一MDS只读690根。SH作者日低1475与本地27日白天低1477存在2点差异，保留未解释冲突。两案三项单位动作情景均INDETERMINATE，合格信号样本0、预测匹配率/成交/收益null、executable=false。周期、VPLUS/BBB、弱侧评级、人工解锁触发及账户连续性均未恢复。本文以下所有日期章节和测试数字为历史冻结记录，不冒充当前总数。

## 当前结论与身份

**2026-10-16补证：4.0.5存在作者明确披露的手动解锁环节，不能预设为全程无人干预系统。** 详见下方“人工参与与交易需求补证”；这不证明全部动作均为手工，也不把2026年的配置倒推为2025年每个案例的配置。

`lms405-evidence-v0.1` 是部分还原的研究工具，不是原作者系统，也不是可执行候选。已实现两腿动作语义、披露时间隔离、区域几何观察和本地行情只读适配；BBB/keybar、行情分类、区域生成、站稳、退出许可没有可辨认公式，仍为 UNKNOWN。独立模式输出 INDETERMINATE，不通过任意 MA/ATR 参数冒充原版。

初始实现定向测试：24 passed；后续批次结果见对应章节。独立审查两项 P2 已修复，包括同事务前缀子状态。

本轮没有订单、Fill、账户、收益、自动晋升、公开 API 或 Runtime 修改。单位数量只用于动作合同验证。继承 [sources.csv](sources.csv) 44 条索引，不将其中所有条目认作 4.0.5：5.0 的风险参数与 6.0 染色规则不加入此版本。

## 规则、来源与验证

|规则|证据等级|实现与验证|边界|
|---|---|---|---|
|相等多空持仓为锁定；恢复多头平空、恢复空头平多|作者明确披露：E41|Position 保存 long/short；LOCK、UNLOCK_LONG/SHORT；完整单位生命周期测试|作者将其比作空仓，本实现保留 gross 两腿；不能抹掉保证金或成本|
|回补与解锁不同|证据支持的候选：E41/E43|REENTER_LONG/SHORT 只接受当前空仓；UNLOCK 只接受等量双腿|没有已披露完整回补时间线，不能推断原触发规则|
|完整区间需触及两个端点|作者明确披露：E41|只输出端点是否在该 Bar 范围；不输出交易许可|跨 Bar 测试的重置与时限未披露；同 Bar 双触及的先后未知|
|大波动短线后回补、小波动稳定惯性持有|作者明确披露的概念：E41|UNKNOWN|波动、稳定性、惯性的阈值和统计窗口未披露|
|近保护区找反向 VPLUS；强弱、趋势中断与 M 段|作者明确披露的框架：E02/E43|UNKNOWN|价格区不能直接变成 keybar；E43 提前保护构成机械等到评级完成规则的反例|
|五 keybar、两结构、BBB|作者明确披露数量，公式未知：E07|UNKNOWN|不以实体比、ATR、突破 lookback 自创参数补齐|
|1/4 系统有人干预，5 有自动运行自述|作者自述：E10/E21|人工事件单独标记，未复刻自动下单|5 的自动化证据不能用作 4.0.5 自动执行证据|

详情：[E41](https://weibo.com/1885745060/Rf0dDugg8)、[E43](https://weibo.com/1885745060/RdYmChTUW)、[E02](https://weibo.com/ttarticle/p/show?id=2309405352159557844998)。其他来源的完整链接和版本归属见索引。

## 输入、输出和动作重放

核心入口 `guiyi_quant.lms405`：

- `Bar`：具体合约、带时区的 completed bar_end、Decimal OHLC；拒绝不完整和非法价格。
- `Zone`：稳定 id、合约、上下端点、known_at、source、可选 expires_at。需显式 Bar.start，且仅 `known_at < bar.start` 且未过期进入观察；编辑后正文不能按原发布日期补填 known_at。
- `Event`：id、具体合约、effective_at、known_at、Action、source、manual。仅事前披露事件进入重放；迟到的事后说明仅用于证据，不改写过去状态。
- `Position`：Decimal long/short；净仓可为零但 gross 非零。初始空仓是单位研究假设，不能作为作者账户事实。可显式传入已知初始快照。
- `apply_action`：空仓进入/回补、等量锁定、解锁、指定腿减持、CLEAR。CLEAR 的 quantity 必须为 gross 总量。非法转换显式失败，不静默净额化。
- `replay_events`：事件去重、相同 id 冲突拒绝、不同合约拒绝、同刻多个动作因顺序不明拒绝。重启可保存 initial Position，但必须用严格晚于已重放游标的事件后缀；不能把旧事件再次加到恢复状态。
- `inspect_bar(mode='author')`：观察可用区域的端点与收盘位置；同 Bar 双触及为 INTRABAR_ORDER_UNKNOWN，始终不冒充突破确认或策略信号。
- `inspect_bar(mode='independent')`：不读取作者区域；原生成公式缺失，环境、信号和建议动作不可判定。

输入的动作是作者行为的归一记录，不是预测。重放输入动作成功不得进入动作预测匹配的分子。本版本没有完整信号策略，不能把所有输出 UNKNOWN 说成无误报。

## 证据集与时间合同

既有 44 条材料全部为已见过的开发证据。本轮 Chrome 重新核对 E43 正文与图片，必要截图保存在原研究包 E43-visible.png（图片只有 875–882 的文字区间，不是带时间坐标的 K 线），重新核对 E41（已编辑）。未新增可冻结的完整行为案例，留出集合为空；不存在盲测结果。

独立审查发现 Bar 内发布区域不能匹配该 Bar 之前的触及；已改为只有节点在 Bar 开始前可用才做几何观察，Bar.start 不明时拒绝观察。事务退出异常也不能保留 WINDOW_READABLE 标签。

E43 2026-08-18 16:33 说明前日按 870–875 防御，回补失败，日内高点 886。缺少原始前日节点发布、实际动作时间、手数和可辨认 K 线周期，不补造完整链条。

E02 2026-10-09 17:22 发布的 FG2701 区域在目标窗口收盘后，不放入此前重放。E11 快照显示 JM 双腿等量，但不能确定进入、锁定、解锁发生时间；FG 空头表格未充分确认版本身份。E35 其他品种的锁仓说明不能替代 FG/JM 完整案例。

保留本轮已访问来源及观察说明；没有系统搜索饱和或读完全量微博。价格完全同为期货也不保证与作者数据一致：物理合约、夜盘交易日、供应商 Bar 边界、周期与取价仍需逐一确认。

## 本地覆盖与实际结果

统一入口 `MarketDataService.query_contract_trading_days`，独立 repeatable-read/read-only 事务，质量和物理端点校验保持不变。仅读取现有 Canonical，不下载、不插值、不缩窗、不换主连。

|请求|1m 结果|此前前缀|
|---|---|---|
|FG2609，2026-08-10～08-21|DATASET_OR_PARTITION_MISSING|本轮未通过主窗口，不声称前缀齐全|
|FG2701，2026-09-21～10-09|2,865 Bar；UTC 09-18 13:01～10-09 07:00|上市以来 56,100 Bar，UTC 01-16 13:01～09-18 07:00|
|JM2701，同上|2,865 Bar；同上|上市以来 56,100 Bar，UTC 01-16 13:01～09-18 07:00|

夜盘属于后续交易日，9月18日 UTC 起点并非越界。数据湖 root 必须显式指向既有权威根，隔离工作区的空数据目录不可替代。初次错误根产生 PARTITION_INTEGRITY_INVALID，纠正根后取得上述结果；未修改数据。

[coverage.json](coverage.json) 保存此次读回；生成的价格路径 [comparison.html](comparison.html) 用实际行情展示。截图周期未确认，因此 1m 仅作价格路径研究，不用于 K 信号验收。没有逐 Bar 作者 OHLC 样本，数据差异与 tick 误差不可计算。

## 可运行命令

从任务/集成仓库根运行，使用现有 API 虚拟环境：

```sh
GUIYI_CANONICAL_DATA_ROOT=/Volumes/扩展盘/guiyi-quant-workstation/data/parquet/canonical \
PYTHONPATH=services/quant-api:packages/quant-core \
/Volumes/扩展盘/guiyi-quant-workstation/services/quant-api/.venv/bin/python \
scripts/research/lms405_replay.py \
--env-file /Volumes/扩展盘/guiyi-quant-workstation/.env \
--frequency 1m --mode author --output /private/tmp/lms405-author-replay
```

`--mode independent` 重跑独立候选模式；缺少区域生成公式时明确不可判定。`--output` 必须为新的研究目录，不允许覆盖原运行。输出 report.json、可读合约的 JSON 价格观察和 comparison.html；原行情 JSON 不作为正式行情资产提交。

## 验收与失败报告

数值：两合约实际价格路径可读；节点误差未知。信号：公式、周期与事前节点不足，误报/漏报均 null。行为：完整且有明确时间的可验收案例 0，匹配率 null；不是 0% 或 100%。成交/收益：EXECUTION_FACTS_MISSING，不计算。

趋势延续、盘整往返、反向冲击只能检查几何观察与拒绝编造行为；尚无原策略规则支持相关信号验收。单位动作生命周期、非法转换、时序冲突、缺失条件、合约边界、strict-before、函数前缀与增量一致性、Position 恢复一致性均有测试；这些测试不证明原策略一致。

独立区域生成、留出行为验证、成本因果研究仍被公式/证据缺口阻断。最小下一步是正常访问同合约的一组连续事前节点与明确动作记录，确认周期和版本后构建真实生命周期样本；FG2609 数据缺口在本轮不下载约束下保留。尚不允许作为 active 策略或进入任何交易阶段。


## 第二批补证：2026-10-11

本批新增 E45–E49 五条详情，复查 E10/E11；索引合计 49 条。关键词 FG2701、JM2701、锁定、解锁。跳过重复转发、其他版本及不增加规则的内容，没有完成搜索饱和或全量读取。详情、预分组和两张必要截图见 [batch2.json](evidence/batch2.json)。除 E45 的 9月17日前缀背景外，新证据日期为 9月28日和10月9日。

E48 明确属于 4.0.5：短线目标 1531.5–1542.5，趋势模式须突破站稳后才跟踪 1554–1571；1517.5 下方开始走弱，再破 1507.5–1512.5 转 M。接近保护区应找反向 V+ 提前锁定，而不是机械等待两个区间全部跌破。作者允许降到 15m，初次保护在波动条件下甚至用 5m。这是当日计划；周期选择、BD 红叉消失、V+、站稳和波动阈值仍未识别，不增加自动信号实现。

E11 图3显示 JM 多空各20；E49 图2显示 JM 多20而未列空，正文明确“预备锁焦煤焦炭”。两图与解除空腿、恢复多头的语义一致，但截图无拍摄时间和账户身份，可能存在多次操作或不同快照条件；不生成虚构 UNLOCK_LONG 事件，不算动作匹配案例。开仓/持仓均价可能是加权账户成本，不当作单笔成交价或行情价。E10 明确为5.0且作者缺席4.0.5，不能用于连接这段4.0.5持仓链。

E46 的899–918与878、E47的1428–1431.5都是有条件的后续观察，版本未明确；895–906、1450–1462已完成的叙述是事后说明，不放入事前测试。E48 23:10评论称节点已由新V+替换并提及夜盘1572；这属于目标日盘之后，不能用于证明日盘兑现1554–1571。E49夜盘也在本轮截至10月9日交易日的行情窗口外。

JM搜索前已保存来源分组：E48/E49为预留验证来源，其余新来源为开发。没有完整冻结规则，读到的新周期裁量也没有改写算法；这不构成策略盲测。若后续用于拟合，须转入开发。所有新正文只证明当前可见内容，未见编辑标记不等于历史原文已证明。

仍为 PARTIAL_RECONSTRUCTION：完整动作案例0，信号/行为匹配和收益均不可计算。下一步只检查同日发布后本地1m的区间几何路径，节点终点误差、站稳和交易执行不互相替代；同日截止只是审计窗口，不是作者区域失效时间。

### 同日几何读回

实际统一入口只读查询通过，结果见 [node-audit.json](evidence/node-audit.json)。9月28日 FG/JM 各225根1m，10月9日 JM345根1m；按 `publication < bar_end - 1min` 排除发布前、发布所在及起点等于发布时间的Bar，各剩150根可观察。10:15–10:30休市，因此本批观察起点均为北京时间10:31。

|来源与区域|发布后同日日盘观察|不能推出|
|---|---|---|
|E46 FG 899–918；条件扩展878|899首次触及10:31；918及878未触及；低893高901|持续压制已确认、878必然兑现、4.0.5信号匹配|
|E47 JM 1428–1431.5|两个端点未触及；低1440高1463|条件失败、作者止损或私有动量公式|
|E48 JM 1531.5–1542.5|1542.5首次触及10:31；1531.5未触及；首次收盘高于1542.5为10:39|完整区间走完或突破站稳|
|E48 JM 1554–1571|1554首次触及10:50；1571未触及；当日余下高1556.5|趋势目标完整兑现；夜盘1572属于本窗口|
|E48 JM 1517.5与1507.5–1512.5|未触及；当日余下低1532|没有提前保护信号或没有作者锁仓|

这是当前可见正文按原发布日期作代理的回看审计，`historical_known_at_verified=false`；不能升级为事前因果一致性。没有完整冻结规则，预留来源也没有动作预测成功率。区域仅观察同一交易日余下行情，不宣称同日后区域已失效。

复现命令（output必须不存在）：

```sh
GUIYI_CANONICAL_DATA_ROOT=/Volumes/扩展盘/guiyi-quant-workstation/data/parquet/canonical \
PYTHONPATH=services/quant-api:packages/quant-core \
/Volumes/扩展盘/guiyi-quant-workstation/services/quant-api/.venv/bin/python \
scripts/research/lms405_node_audit.py \
--env-file /Volumes/扩展盘/guiyi-quant-workstation/.env \
--output /private/tmp/lms405-node-audit-new
```

本批验证：`pytest services/quant-api/tests/lms405 -q` 26 passed，新增发布起点隔离与空样本不冒充失败的测试；研究脚本和测试 `ruff check` 通过。未修改策略纯函数、正式数据或 Runtime。

独立 Review 完成：无 Confirmed Issue；核对实际 JSON 与截图一致，另隔离验证事务退出失败保持 BLOCKED。允许集成 develop，仅限补证与几何审计；当前正文历史可知性、账户一致性和完整动作链仍是验证缺口。

### 焦煤日夜持仓报价与恢复时钟

本次补读E11日盘图3及E49夜盘图2。E48 10:14的短线跟踪区为1531.5–1542.5，突破站稳后才考虑1554–1571这一条件趋势区。1517.5和1507.5–1512.5分别为走弱及M参考，作者允许先寻找空向VPLUS保护。归档提到BD红叉消失，未保存可对到行情的标记。E48、E49的直接原链接在公开阅读入口不可读，本轮使用已留存图片及正文摘要。JM2605的K01另明确保护可用15分钟甚至5分钟，锁定后先等波动稳定，再评估是否解锁。K04当前编辑后文本还提多向VPLUS，未直接标4.0.5。上述线索分别约束保护周期、恢复前置条件和风险提示。 [E48计划](https://weibo.com/1885745060/RlQ6sB0U1) · [JM2605周期与恢复](evidence/JM2605_PERIOD_RECOVERY.md#1-明确405的周期用途)

后续补到E48同帖新浪公开转载，可逐段复核。原文把5分钟明确用于当天条件下的初次锁定，15分钟对应降级跟踪。1531.5–1542.5是多单短线止盈跟踪区，突破站稳后才能跟踪更高趋势区。没有明确把其中一个端点指定为晚上撤保护腿的价位。两张持仓帖的公开原链接和转载候选仍不可读，沿用已归档原图。 [E48公开转载](https://www.sina.cn/news/detail/5352051768821609.html)

|来源与发布时刻，北京时间|焦煤截图|报价对照|
|---|---|---|
|E11，10月9日15:24，混合系统日志|多20、今20、开均1490.12、价差49.38。空20、今20、开均1543.30、价差3.80。|两腿分别反算1539.50。与菜油、焦炭、铁矿、橡胶四行同时相容的唯一分钟为15:00，五个收盘价也同时吻合。PVC系显示小数取整敏感性，加入后结论一致。|
|E49，10月9日21:58，正文明确4.0.5|多20、今0、开均1490.12、价差60.38，未列空。正文说预备锁焦煤和焦炭。|反算1550.50，焦煤单行有8个候选分钟，结束于21:37至21:57。五行只在21:56的分钟范围共同相容，无共同收盘，加入PVC则无共同分钟。保留8个候选及未知拍摄时间。该夜盘归10月12日交易日。|

两图的20手多腿与跨交易日承接相容。在行情同源及显示有效的假设下，E49发帖前夜盘最低1533，无法在当夜从零新建整条开均1490.12的多腿。仍缺账户连续性、日图逐行系统身份及空腿状态。作者夜盘评论描述锁定为多空对开，未在此给出焦煤撤腿或成交记录。 [E11原帖及归档图](https://weibo.com/1885745060/RlS8pn2fR) · [日图](evidence/day-holdings.png) · [E49原帖](https://weibo.com/1885745060/RlUIugLoT) · [夜图](evidence/night-holdings.png)

|研究问题|完成行情的约束|
|---|---|
|日图今空20能否由当日15分钟空向候选整条形成|E48发帖后，唯一15→15空向确认收1539.5，时间为15:00。确认可用时点晚于Bar结束，至该交易日收盘已无后续分钟，整条20手须更早或来自模型观察范围之外。1→1候选13:34、14:27，5→1候选13:43、14:46，5→5候选13:45、14:50。只用这些候选后开始的完整分钟，其价格范围均可容纳整20手的开均1543.30。日盘10:15后最低1532，未到1517.5或M。|
|假定日图后曾恢复原多，哪些几何可早于夜图|1→1于21:05收1540、21:27收1543.5，5→1于21:12收1540.5，三条均早于8个焦煤报价候选的分钟起点。只有21:27收盘严格高于1542.5。1542.5来自短线跟踪区，严格收过仅作敏感性，作者未将它指定为撤腿条件。5→5首次多向是22:05，15→15首次是23:00，均不能解释夜图前的恢复假设。|
|夜盘能否用条件趋势区回填早期动作|21:58发帖前高1558.5、低1533，未到1517.5或M，也未到趋势区远沿1571。1571首次方向达到在22:58，23:10的替换评论更晚。仅凭价位经过与后发文字不能证明站稳、恢复许可或此前已切换计划。|

这次能排除收盘后才用该15分钟近似确认开出日图全部空腿的解释。较早的快周期候选仍可作为价格和时序解释，保护区为何未触及、是否提前操作、BD消失发生于何时、波动是否稳定及实际撤腿均未知。作者可评分动作仍为0。读取过的E48、E49只用于开发校验，未作盲测。

```sh
PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research \
services/quant-api/.venv/bin/python scripts/research/lms405_jm_oct_recovery_clock.py \
  --env-file .env --output /tmp/lms405-jm-oct-recovery-clock-new.json
```

统一MDS复算两个交易日的6个实月合约，合计4,140根1分钟。另核焦煤138根5分钟及46根15分钟与分钟重聚合一致。25个时序前缀通过，两个输出逐字节一致。定稿 `output/lms405-jm-oct-recovery-clock-20261126/final-a.json` 的SHA256为 `00de58c37951973e50c262ba2b6981ec8878b4b2baaa34a557e5a00bf03d0167`。

## 前五步推进：第三批研究

本批按动作时间线 → 行情对齐 → 关键K → 环境 → 区域顺序推进，新增正常 Chrome 详情 E50–E58 共9条，索引累计58条。覆盖新材料日期2025-02-05至2026-09-23；关键词 FG2701、JM2701、keybar、tbar、ibar、BBB，并沿E53引用阅读E54。摘要未打开、重复转发和不适用于商品4.0.5的股指1.0案例不计入详情数量。本批不是20～30条完整批次，不满足搜索饱和停止条件。证据分组统一为开发材料，不能算盲测；E48/E49若用于后续规则拟合也必须转为开发。

### 1. 动作链：部分完成

[action-timeline.csv](evidence/action-timeline.csv) 将计划、自述、快照分别保存，发布时间和实际动作时间分开。新增玻璃9月14日4.0.5“做了一次止盈、夜盘再看回补”的自述；9月23日图2显示FG701多20、开仓均价923.5、持仓均价931.0、今日数量0。FG701依据合约标签规范化为FG2701；这不是从行情价猜合约。未列空腿不能当作证实空腿为0，均价也不能当作单笔成交价。

这些与9月1日、4日持多和既有9月17日持空材料之间缺少操作明细，不能连成一次完整反转。JM9月21日寻找多V+保护空头是下一阶段计划，不能生成已执行LOCK事件。9月23日截图未列JM也不能证明已清仓。E11与E49的双腿/单腿展示仍不能推出唯一解锁路径。完整、有时间数量的真实生命周期案例仍为0。

### 2. 行情对齐：本地覆盖通过，作者逐Bar对齐未完成

新增 [alignment-audit.json](evidence/alignment-audit.json)；通过统一MarketDataService和只读事务读取同一窗口，不自行聚合，不下载，不替换主连。

|具体合约、交易日窗口|1m|5m|15m|
|---|---:|---:|---:|
|FG2701，2026-09-21～10-09|2865|573|191|
|JM2701，同上|2865|573|191|

这六组请求均通过入口质量与覆盖检查。E51文字低1487、高1533.5与本地9月21日含前一夜盘的交易日345根1m extrema完全一致，价格差为0。仅取北京时间9:00以后至15:00的225根日盘，低1503.5，与作者低点差16.5，高点仍一致。两种口径同时报告，不挑选匹配口径冒充已确认作者定义；合理推断作者“日内”包含夜盘，替代解释包括引用其他观察范围。逐Bar OHLC、作者取价供应商和确认时间仍未知。

E48公开文字允许15m或5m保护，并不证明某张截图采用哪个周期；E55的15m属于旧JM、月份和版本未知，不能移用到JM2701。作者可辨认Bar样本数仍0，信号验收资格为false，tick误差未知。FG2609缺口仍保留本轮不下载边界。

复现新增审计（output必须不存在）：

```sh
GUIYI_CANONICAL_DATA_ROOT=/Volumes/扩展盘/guiyi-quant-workstation/data/parquet/canonical \
PYTHONPATH=services/quant-api:packages/quant-core \
/Volumes/扩展盘/guiyi-quant-workstation/services/quant-api/.venv/bin/python \
scripts/research/lms405_alignment_audit.py \
--env-file /Volumes/扩展盘/guiyi-quant-workstation/.env \
--output /private/tmp/lms405-alignment-new
```

### 3. 关键K：约束明确，公式未识别

E53明确keybar是VPLUS信号，空间是使用信号的位置；E54说明空间、时间信号的先后均可能，不能硬编码“进入区域以后才允许出现keybar”为原版规则。E07披露五keybar、两结构；名称不能直接套通用同名蜡烛图公式，也未确认五个名称逐一映射五类。

E58螺纹案例明确说即便不用专门BBB，VPLUS信号也能锁定。结合E07，合理推断二者不是可以直接替换的同一算法；替代解释是VPLUS披露BBB的部分基础信号。E58版本未明确，不能作为4.0.5具体触发实现。E55的ebar+tbar仅有描述，无带时间的OHLC；其15m pinbar也是文字，不是golden Bar。BD红叉、五型参数、两结构组合与确认条件仍UNKNOWN，核心不增加自动识别器。

### 4. 环境：找到分类约束和反例，阈值未识别

E01的L低效、M反向动量、S肥尾是概念，ATR与左侧4～6根Bar的参考不等于确定公式。E57称一侧双节点完成为强势多头循环；必须先识别节点身份、钟摆起点和有效测试，不能用两个任意高点代替。E51显示强侧1483.5～1492未完成，也会出现弱侧1508.5～1531的M冲击；该帖版本未明确，只作为框架反例。E43/E48进一步支持保护可以早于评级完成。波动、惯性、动量与趋势中断的计算阈值仍UNKNOWN。

### 5. 区域：一个锚点线索明确，完整生成仍未知

E57图中文字说明987是前高左侧公共锚点。这仅是一个可辨实例，未披露前高选取lookback、确认延迟、区间宽度或多级节点关系，不能推导所有区间都由前高生成。E56说明部分节点用完才公开；不能把后验数值倒填为历史当时可知。E48评论提供新V+替换节点的线索，但替换范围、更新时间、过期规则未披露。

E55把跳空跨过1140～1144称为逃避阻力测试，构成“收盘越界即有效突破”的通用反例；月份及版本不明，不写入4.0.5固定gap规则。该帖还纠正J/JM自述错误，说明作者文字也需要合约核验。区域生成、更新、失效、突破站稳和压制仍UNKNOWN，独立模式继续INDETERMINATE。

详情：[E50](https://weibo.com/1885745060/RjpcGkbtf)、[E51](https://weibo.com/1885745060/Rj8UtoViI)、[E52](https://weibo.com/1885745060/Ri4MIBhEZ)、[E53](https://weibo.com/1885745060/QzPwlpQ6w)、[E54](https://weibo.com/1885745060/Pv1jPpn5K)、[E55](https://weibo.com/1885745060/PcU1jok2E)、[E56](https://weibo.com/1885745060/Rg68t1asH)、[E57](https://weibo.com/1885745060/Rgyr9hxIZ)、[E58](https://weibo.com/1885745060/Q0JPx37RQ)。必要少量摘要和图片位置在索引；E53部分评论被防火墙隐藏，E58两张图已查看，只有节点文字，没有BBB公式或K线OHLC。当前编辑标记只证明当前状态。

[rule-identification.csv](evidence/rule-identification.csv) 保存11条约束、来源、反例/被排除捷径和公式缺口；[batch3.json](evidence/batch3.json) 保存各步状态与覆盖边界。研究结果为PARTIAL：前五步均已推进，未全部达到原版识别验收。未识别私有公式不能从收益最大化补出，未建立自动交易策略或计算作者收益。

下一步先寻找同合约、明确周期、带时间OHLC的关键K原始图与连续动作披露，将一个可辨样本做逐Bar对齐；只有明确形态才进入候选实现，仍不接入执行。

本批定向验证：`pytest services/quant-api/tests/lms405 -q` 31 passed；研究脚本与测试ruff通过。新增测试覆盖日盘排除夜盘、完整交易日对照、不以高低点相等认作K线一致、缺失数据与事务退出失败。此前24/26条测试结果为各批历史记录。

第三批独立Review完成：无Confirmed Issue；允许集成develop，仅限补证与行情对齐研究，不表示前五步原版识别完成。

## 后续六个工作包：设计与研究工具 v0.1

2026-10-11 owner要求跳过暂不可用的Chrome补证，继续设计开发。此前过程列表到第10步；本轮将最后交付拆为失败归因与研究包交付，形成6～11六个工作包，不扩展为自动交易。它们依赖前五步的公式和证据；当前交付是可运行验证工具，原版策略仍部分还原。

|步骤|设计及已实现工具|当前原版验收|
|---|---|---|
|6 决策与持仓管理|外部条件为true/false/未知；全真才检查两腿动作合法性；空条件不可判定；保存来源、未知和拒绝依据|入场、保护、解锁、回补、退出许可及周期切换未识别|
|7 冻结与重放|规则范围、版本、冻结时刻和代码/证据digest进入指纹；checkpoint保留具体合约、两腿和游标；只接受严格事件后缀|冻结的是已实现语义与未知范围，不是原版完整公式|
|8 留出与跨合约验证|已见/拟合材料隔离；对齐标签分别计算匹配、错配、误报、漏报、不可判定；节点误差使用Decimal/tick|未见留出0；无作者golden Bar或完整动作预测样本|
|9 因果可执行性|核对必要规则身份及19项调用方证据声明，任何缺失均BLOCKED|没有撮合或成本计算；execution事实不足；不运行收益研究|
|10 失败归因|公式、行为、对齐、数据、访问、留出缺口附来源链接；未解析的旧索引引用单列|失败报告不等同于原版策略失效结论|
|11 研究包交付|离线命令读取现有来源/约束/时间线，生成JSON、CSV、Markdown和输入哈希；输出目录必须新建|工具可交付，完整复刻仍PARTIAL|

纯函数入口新增 `guiyi_quant.lms405.validation`。`decide`只检查外部给定条件及动作状态，不识别信号；输出固定`original_trigger_identified=false`、`executable=false`，不得作为原版预测。False明确拒绝，未知不伪装成HOLD；有False同时保留其余未知。真实数量未知时仍沿用单位研究语义。

`advance`在现有`replay_events`上增加冻结身份与严格游标。迟到或等时披露不修改历史，冲突与跨合约沿用原拒绝合同；重启必须输入游标之后的事件，不重复整个事件列表。checkpoint同时保存已处理事件ID和内容摘要，拒绝跨重启复用ID修改内容；它是披露动作的研究状态，不是账户Position事实。

`compare_labels`要求一一对齐的真值与预测，`NONE`仅表示明确披露的无信号/无动作；Python None为未知。未知真值不作负例，未知预测单列unresolved、不进入match分母。错误方向计mismatch，不混同absence型误报/漏报。无可评价样本时match_rate=null。作者动作重放不能填进同一作者动作的预测分子。时间容差匹配、场景完整覆盖和真实信号误报/漏报仍需已识别算法与人工标注样本，当前没有宣称已完成。

`holdout_status`只筛查已见/用于拟合污染：ELIGIBLE_NEW_EVIDENCE不保证独立性、代表性或足够样本。`causal_preflight`是显式的调用方证据声明清单，不能自行证明声明为真，也不能代替数据质量、成本或执行事实核验；READY_FOR_CAUSAL_STUDY仅允许后来研究，不代表已有Fill、收益或允许Runtime。

本次实际研究输出：[report.md](evidence/validation-v0.1/report.md)、[report.json](evidence/validation-v0.1/report.json)、[failures.csv](evidence/validation-v0.1/failures.csv)。58条来源、11条约束，完整作者生命周期0、作者Bar样本0、留出0；因果状态BLOCKED，匹配率null。未访问新增微博、读取新行情、下载、修改正式数据、active策略或Runtime。旧约束K03的“既有索引”不是精确source id，单列未解析引用，不作为精确规则证据补造链接。

运行命令（freeze-at保存本次冻结时刻，output必须不存在）：

```sh
PYTHONPATH=packages/quant-core \
/Volumes/扩展盘/guiyi-quant-workstation/services/quant-api/.venv/bin/python \
scripts/research/lms405_validation_package.py \
--freeze-at 2026-10-11T14:39:31+00:00 --output /private/tmp/lms405-validation-new
```

定向测试覆盖未知/false差异、非法输入、锁定和恢复、冻结身份变化、strict-before、同刻冲突、严格后缀、前缀/增量/序列化重启一致性、留出污染、零样本和无成本净仓保护。测试中的动作与声明是合同样本，不冒充作者实盘。脚本集成测试另核对真实已有58条索引和新目录禁止覆盖。

本轮最终验证：LMS定向测试45 passed；Ruff、diff及定向secret scan通过。独立Review发现跨checkpoint重复ID冲突未拒绝；先复现失败测试，再加入事件身份历史，回归通过。原版公式、作者行为和因果收益的验收仍被已列缺口阻断，允许集成develop的范围仅为研究验证工具。

## 人工参与与交易需求补证：2026-10-16

本批新增13条详情，保存在[增量索引F01–F13](evidence/author-control-20261016.csv)，不改写此前58条来源及其冻结报告。检索为作者主页的`4.0.5 确认`、`4.0.5 自动`、`4.0.5 BBB`、`4.0.5 解锁`、`4.0.5 手动`；解锁检索查看首屏之外结果。日期覆盖2024-03-09至2026-10-13，全部属于开发材料，不是盲测。复读2025年7月27日JM2509复盘不计新增。

### 自动化边界已有直接证据

- [F05：2026-07-03](https://weibo.com/1885745060/R6YXq8y3W)明确写“解锁是需要手动处理一下的”，且因当天顾不上而延后处理。[F06：7月8日](https://weibo.com/1885745060/R7HfFw6LJ)说作者不在导致错过时间及合适的V+，当天才恢复4.0.5运作、等待解锁。这是人工参与的直接文字证据；具体是手动下单、点击确认还是调整配置仍未知。
- [F13：6月18日](https://weibo.com/1885745060/R4EHFgx2A)描述误平菜油空单后手动续上。这类行为不能从行情信号推导；研究应记录独立人工干预及原因，不能强迫确定性策略解释所有持仓变化。
- [F01：5月27日菜油](https://weibo.com/1885745060/R1lYN9aE0)说4.0.5已锁定，之后需要本人建立新的强弱分水岭。它支持人工参与建模的线索，不证明软件如何接收区域，也不证明每个区域都由人工计算。
- [F02：10月13日](https://weibo.com/1885745060/RmtQwF4sz)分别说明4.0.5休息、5.0全自动挂机。不能将后者的自动化描述移植到前者。作者称系统已锁定仍属于行为自述，不等于获得自动订单日志。

忠实实现的边界因此是：已识别计算和两腿语义可程序化，未识别条件输出UNKNOWN；有证据的人工环节必须保留显式输入及时间。缺失人工处理记录时不能模拟其已经完成。该要求是研究数据合同，不是当前连接Broker、增加人工交易界面或发送订单的授权。

### 同一个信号可以保护，但不一定可以反向建仓

[F03：2025-07-18 SH2509](https://weibo.com/1885745060/PBGtxroCE)明确4.0.5的BBB在5m更高位置锁定，又说明该环境下连续抓M策略当时未纳入4.0.5，所以后续M没有参与。作者解释，发现保护用的空头信号并不改变交易需求。这排除了“反向信号出现→自动反手”的复刻捷径；不排除其他环境或其他时间的4.0.5抓M。

[F09：2026-06-05 OI2609](https://weibo.com/1885745060/R2IUYCQHj)则明确描述4.0.5解锁做空抓M，作为短线需求处理；同时描述5.0的止盈后回补头寸退出。两套版本和两种动作不能合并。两例共同要求把**信号、环境/需求许可、动作语义**分开，但尚未给出环境选择或抓M许可的完整算法。

### 恢复条件与失败案例

[F07：2026-08-10 RU2609](https://weibo.com/1885745060/RcL9GgTAt)以强侧16955–16975未完成解释判弱与锁定，转强才解锁，否则考虑下一个方向。强弱转换、完成及确认公式仍未知，不能补成收盘突破两根等任意规则。

[F10：6月12日10:09](https://weibo.com/1885745060/R3Kdrj78Q)自述菜油、橡胶、焦煤、焦炭等解锁；[F11：14:10](https://weibo.com/1885745060/R3LNq7ant)说早上解锁的一批再次被锁。后者没有逐一列明品种，不能合成“焦煤已再次锁定”的唯一交易记录。[F12：23:11](https://weibo.com/1885745060/R3Pl4qsAS)则明确4.0.5再次锁玻璃和纯碱，并把短期解锁再锁视为盘整迹象；仍没有短期阈值，不能生成新的盘整分类公式。

[F08：2026-05-21 JM2609](https://weibo.com/1885745060/R0roUmhY8)提供明确4.0.5焦煤案例：多向循环在1223–1228.5区域失败后，作者描述锁定多单抓M、再解锁回补空向的任务。图1是区域说明，不是带时标K线；正文不足以唯一确定平哪腿、何时另开及真实数量。可以作为后续连续详情取证入口，不能当成已完成的生命周期匹配样本。

[F04：2024年5.0研发说明](https://weibo.com/1885745060/O4eSpd3Iw)涉及入场变化、BBB重新细分和风控方向变化。它仅用于隔离版本，不能把研发中的5.0设想或后来的5.0风控倒填4.0.5。

本批13条详情均正常访问，F08查看图1，其余以正文为证据且未核验持仓图；新读材料未提供可验收的逐bar OHLC、完整时间数量或真实订单。未见编辑标记不等于历史正文已证实；有编辑标记的F02/F04/F12只记录当前版本。其他版本拟合收益和无新增信息日志筛摘要后跳过，未统计全量摘要，未达到检索饱和。

结论仍为部分还原。新增确认的是人工参与和交易需求边界，未新增私有公式、确定性自动解锁器或收益结论。局部JM2509事前区域及120分钟研究重放保存在工作区`output/lms405-jm2509-version-20261016/`；它是具体历史开发案例，不改变本手册的原策略验收状态。

## 2026-10-17：JM2609前日计划与连续持仓核验

作者流程汇总见[AUTHOR_STRATEGY](AUTHOR_STRATEGY.md)；本轮新增[案例报告](evidence/JM2609_MAY_CASE.md)、[G01–G09索引](evidence/jm2609-may-20261016.csv)与[机器几何输出](evidence/jm2609-may-geometry.json)。G07为F08复读，其余8条新增详情，不改旧索引及冻结身份。

已找到5月20日明确4.0.5的JM2609计划及5月20–21日四张持仓图。只读MDS取到1035根1m；本地5月21日高1225低1189.5与F08披露相同；5月20日低1196.5等于G02区域端点，不计独立极值验收。截图显示空20/1213、多20/1206、双持20/20、空20/1215.88的不同快照，但同账户、未列腿数量和中间动作未核实，不能拼成已确认成交链。深色回报表不能绑定白色持仓表或4.0.5。原版合格信号Bar、本批完整动作案例均为0，收益保持未知。

新增固定样本脚本`scripts/research/lms405_jm_may_case.py`仅复用已有几何与日盘核验函数，绑定输入CSV哈希，无行情resolver、订单、信号公式或生产写入。未核实历史修订的文章不能晋升为事前证据。定时研究任务`lms-4-0-5`已按用户要求删除，继续读取时Mac锁屏，解锁前只处理离线材料。

本轮验证：`PYTHONDONTWRITEBYTECODE=1 PYTHONPATH=.:services/quant-api:packages/quant-core:scripts/research services/quant-api/.venv/bin/python -m pytest -q -p no:cacheprovider services/quant-api/tests/lms405` 为58 passed；新增脚本ruff通过；固定数据复算、拒绝覆盖及哈希不符拒绝均通过；CSV/本地文档引用、定向secret scan和diff检查通过。独立Review复算数值0差异，并要求收窄5月20日极值证据归属；修正后复核允许研究范围集成develop。原截图未获独立网页核验仍保留风险，不宣称原版复刻完成。


## 2026-10-17：解锁后继续图解取证与5m局部对照

Chrome恢复后沿G09找到3月10日ibar图，但周期和版本仍不明。进一步搜索BBB，取得7月22日焦煤5m图、早盘双持及午盘恢复材料。详见[信号链报告](evidence/SIGNAL_CHAIN_JULY22.md)、[H01–H12索引](evidence/signal-chain-20261017.csv)和[机器几何输出](evidence/jm2509-july22-geometry.json)。12条记录含E24复读，新增唯一来源11条，不改变旧冻结报告。

本地只读MDS取得JM2509两个交易日138根5m。09:10严格内包、09:15跌破其低点与作者图形相容；候选顶部本地1035、作者1034.5，差0.5。作者图时间、版本和逐根OHLC未知，合格原版信号仍0，未算匹配率或收益。脚本`lms405_july22_geometry.py`是固定样本几何审计，不是信号识别器；未修改核心策略、active、Runtime、Canonical或数据库。

另保存方法约束：VPLUS为BBB精简版；M盘整单循环试错；趋势中提前保护和指定阻力附近不加仓；高频锁定的人工控制。均保留场景及版本范围，不补造环境、区域、keybar和次数阈值。

本批冻结数值、CLI确定性、拒绝覆盖/输入变更、CSV/引用、Ruff、secret与diff验证通过。独立Review离线重算通过，允许研究范围集成；原网页未独立复读，行情CSV仅保留本机output、未随Git分发，边界已明示。E09原理论引用复查仍为作者设置不可查看（120002）。这不是公式识别成功或完整复刻结论。


## 2026-10-17：公开案例条件实现

本轮方案为“缺口定向取证 → 提取案例条件及反例 → 接入既有许可/双腿检查 → 时序与否定样本验证”。[条件研究报告](evidence/PUBLIC_CONDITIONS.md)记录I01–I14（含E07复读，新增唯一URL13条），及区域角色前推、特殊GAP、先压制再新破位、形态被环境拒绝和抓M失败图解。I09/I10重复正文不计独立样本；会员标记内容只使用当前账号正常可读范围，无购买或私信。

新增`guiyi_quant.lms405.public_conditions`，研究身份为`lms405-public-conditions-v0.1`：公开路径内AND、路径间OR，条件按合约/案例隔离，严格可知时间，观察顺序不明则不可判定，复用既有两腿状态合法性。输入仍为外部证据条件，不是OHLC自动分类。未改现役公式、候选收益、Runtime或生产资产。

[四组案例](evidence/public-casebook.json)及[输出](evidence/public-case-results.json)中，三组不可判定，一组因作者拒绝上下文而不满足该公开路径；初始仓位均为单位研究假设。原版信号合格样本及留出均0，不能报匹配率或盈利。可运行命令及具体公式缺口见报告。

当前实际验证：新增8项条件测试先因功能缺失失败，再通过。独立Review另发现阅读时间可能冒充市场先后，编译器回归先复现，再修复为必填时间类型且仅EVENT_TIME能比较事件顺序；LMS相关测试67 passed。确定性复算、拒绝覆盖、来源/引用、Ruff、secret及diff通过；独立复审关闭P2，允许研究范围集成。当前网页及历史版本仍未获独立核验，不宣称原版复刻完成。


### BBB持有与动能补查（2026-10-17）

追加[J01–J03](evidence/bbb-followup-20261017.csv)三条新详情及[说明](evidence/PUBLIC_CONDITIONS.md#9-继续追查bbb信号存续gap延续与动能不足)：PS2508的GAP结构延续、SI2509图注5分钟ibar和8865位置、裸K与路径匹配问答。版本与作者Bar仍未确认；未读取新行情或修改冻结四例/代码。尤其不能将“全天pinbar低点未破”倒灌到开盘时刻。原版完整复刻仍为证据不足。

### JM2605保护周期与恢复补证（2026-10-17）

[K01–K07](evidence/jm2605-period-recovery-20261017.csv)为7条新增详情，覆盖2026-01-07至02-05。明确4.0.5的当次15m/5m保护用途及锁定后等波动率稳定再评估恢复；核对前日区域、次日GAP图和午盘/收盘双腿展示。实际Bar时刻与完整信号周期仍缺，未用其他日期补周期或扫描行情反选。具体版本、编辑更正和截图边界见[案例说明](evidence/JM2605_PERIOD_RECOVERY.md)。

本轮只有证据文档更新，来源去重、CSV字段/身份、本地引用、定向secret及diff检查通过；未改代码、未读新行情或跑收益回测。合格原版逐根样本仍0，不把既有工具测试当成信号验收。下一线索为2月4日夜盘及2月5日早盘中间记录。

### JM2605连续案例与价格核验（2026-10-21）

新增[L01–L08](evidence/jm2605-feb-timeline-20261021.csv)及[连续快照、节点前推与本地结果](evidence/JM2605_PERIOD_RECOVERY.md#6-2026-10-21补查连续快照与节点前推)。本轮只读MDS取得两交易日690根1m，核对白盘极值；未借此推断作者周期。前两步仍部分完成：状态链支持条件性路径，真实成交与完整原版信号样本未取得。原版逐根合格新增0、留出0、成交/收益不计算；核心、独立候选及冻结四例未改。

### 焦煤信号图定向补查（2026-10-23）

新增[M01–M02](evidence/jm-signal-followup-20261023.csv)，核对JM2601锁定后另行抓M及JM2509旧版对照图。详见[规则边界与未识别项](evidence/JM2605_PERIOD_RECOVERY.md#7-2026-10-23扩查保护与抓m策略分开)。原版新增合格Bar样本0；本轮不读新行情、不改公式、不计算成交/收益，继续沿11月28日原文与1061.5技术图解定位。

### 九项后续工作执行进度（2026-10-23）

owner已交办按序推进；不需要为每一项重复授权。此表为当前研究验收状态，不是完整复刻声明。

|顺序|本轮推进与剩余条件|状态|
|---|---|---|
|1 引用链|找到28日双持、1日午盘多腿及真正保护图；28日完整原计划、原账户成交链仍缺|部分完成|
|2 逐根样本|新增图明确pinbar、两低一高和策略身份，但无周期时间轴，合格新增0|证据不足|
|3 信号规则|补pinbar保护、结构与空间配合、ibar后再锁与再试错；识别公式缺失|部分还原|
|4 环境区域|分别记录27日、1日早盘与晚版区域；节点生成和环境算法未知|部分还原|
|5 持仓管理|补短线抓M结束回归左侧试错、条件性恢复、多腿20到22的数量变化；真实数量政策和退出触发未知|部分还原|
|6 确定规则实现|复用既有检查器加入两个独立必要条件情景，未将描述猜成行情公式|条件表达已实现，原版自动计算未完成|
|7 作者区域重放|新增两例均不可判定，缺作者Bar/信号与历史版本，未伪造动作匹配|未通过行为验收|
|8 独立生成与留出|依赖3–5规则和新留出样本，未使用已读资料冒充盲测|未开始|
|9 带成本回测|依赖行为规则、数量和执行事实；本轮不运行收益实验|未开始|

成果与复算见[JM2601连续研究](evidence/JM2601_RECOVERY_CHAIN.md)。下一最小取证为27日午盘、1日早盘原持仓及28日计划；若仍无周期图，继续查信号原件，不能用价格最佳拟合补身份。自动执行、策略晋升与Runtime接入不在这份研究任务中。

### 原始持仓与28日计划形态补查（2026-10-23后续）

已补[27日午盘与1日10:04原持仓](evidence/JM2601_RECOVERY_CHAIN.md#6-三处原始记录补查2026-10-23后续)，来源[O01–O03](evidence/jm2601-original-records-20261023.csv)。多22手已在10:04展示，不能定位为午盘新增。另有玻璃因滑点改手动执行的作者自述，保留品种范围及执行事实限制。28日作者明确不排版文章而发专属微博，故取证对象改为28日焦煤专属帖；当前未定位正文，不记为删除、权限阻断或完整计划已取得。其余公式、逐根准入、留出及收益状态未改变。
