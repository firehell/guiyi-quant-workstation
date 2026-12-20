# 临期期权买方离线研究工具

适用于已有 OEB8、OEB9 格式的本地研究批次。所有路径从仓库根目录指定，数据和结果仅放在 Git 忽略的 `output/` 下。保留原归档，不从归档导入 Python 代码。按[离线批量研究](../DEVELOPMENT.md#离线批量研究)配置开发环境及共享计算名额。

## 复核成交与重新撮合

先将 `LEGS_SHA256` 设为从已核对的批次记录取得的 `legs.json` SHA-256。常规、敏感性、稳定性三组输入各用自己的摘要。以下以常规批次为例。

```sh
api=services/quant-api/.venv/bin/python
batch=output/oeb-stress-20261220
"$api" scripts/run_research.py scripts/research/oeb_plus.py verify \
  --legs "$batch/legs.json" --sha256 "$LEGS_SHA256" --reference "$batch/native.json.gz"
"$api" scripts/run_research.py scripts/research/oeb_plus.py replay \
  --legs "$batch/legs.json" --sha256 "$LEGS_SHA256" --reference "$batch/native.json.gz" \
  --output output/oeb-replay.json.gz
```

- `verify` 只读校验归档摘要、订单与报价先后、盘口可成交量、成交、费用、现金和净额。无需启动 Plus。
- `replay` 通过工作站已有配置调用 Plus 4.5.0 的期权对手价撮合器。可省略 `--reference`，提供时会先核验旧归档。新旧结果分别与相同的固定输入核对，成交编号由引擎生成，须各自唯一。内部适配器 `oeb_matcher.py` 无需单独运行。合约元数据摘要或引擎版本变化后须重新核验适配器。
- 每条记录包含合约及时间信息 `x`、数量 `qty`、买入报价 `buy`、分笔退出 `sells` 和跨日结算价 `marks`。时间按北京时间处理。仅支持甲醇、棕榈油、白银的已选物理期权，沿用归档每手费用 0.5、0.5、2 元，甲醇和白银平今免收。每条路径独立使用 100 万元核账，不能加总为共享账户收益。
- 回放仅验证给定订单和分配好的报价。未重新选择行权价、生成信号、搜索全部历史盘口或模拟组合资金竞争。

## 风控路径、筛选与稳定性

```sh
api=services/quant-api/.venv/bin/python
batch=output/oeb-stress-20261220
"$api" scripts/run_research.py scripts/research/oeb_stress.py paths "$batch" --output output/oeb-paths.csv
"$api" scripts/run_research.py scripts/research/oeb_stress.py screen "$batch"
"$api" scripts/run_research.py scripts/research/oeb_stress.py screen "$batch" --retention 85 --output output/oeb-screen.csv
"$api" scripts/run_research.py scripts/research/oeb_stress.py stability output/oeb-stable-20261220
```

| 操作 | 本地输入 | 验证范围 |
| --- | --- | --- |
| `paths` | 预设.json、决策前特征.csv、候选路径.csv | 按节假日、流动性和市场环境过滤，在同一合约已提供的退出路径中取最早指令。组合降仓留给账户层处理 |
| `screen` | 预设.json、全矩阵.csv，默认另读筛选对照.csv | 检查四段样本、四种组合与单边 1、2 跳的完整性，按原版重算收益保留率和回撤改善。默认逐项比对旧表，显式指定保留率百分比时只重算筛选 |
| `stability` | 冻结.json、稳定性全表.csv | 核对长假、报价时效、延迟和盘口缩量情景，以及相对冻结组的净收益差和回撤差 |

筛选和稳定性核验使用已有组合统计，不重算组合收益。所有输出均须指定不存在的新文件，父目录须已存在。研究工具不连接交易账户，不启用运行服务。

## 历史信号与账户口径

第七批归档信号表中的“持仓占用”指上游信号占用期。即使方向过滤排除了入场，原占用期仍会挡住后续信号。该标记不能用来统计账户持仓、成交或资金占用。第八批路径选择只使用已提供的候选和退出路径。第七批独立主力与分钟聚合代码留在历史原件中，不能作为工作站行情入口。

## 本地测试

```sh
PYTHONPATH=.:services/quant-api:packages/quant-core services/quant-api/.venv/bin/python -m pytest -q tests/unit/option_research
```

测试使用构造的边界案例。真实批次复核需另备本地归档。

## 第十批本地前瞻

第九批参数、事件去重和首 30 组计数沿用原目录。仅在持有本机隔离研究资产的工作区运行，密钥不写入输出。保持原定盘中与盘后两个会话任务，不安装服务或连接券商。前瞻目录为 `output/oeb-stable-20261220/前瞻`，观察目录为 `output/oeb-watch-20261220`。

- 观察目录的 `watch.py live` 先保存原始信号与模拟交易提醒，再调用 `scripts/option_forward.py` 的 market、controls_live。正式时段与主力来自原工作站读取器，实际标的和期权按物理合约核对。静默窗口也抽查实值一档，已选合约复用观察时的一档快照。行情按交易日验证同合约前缀；无当段报价、时间回退、越界或来源冲突都要核查。仅在窗口内及持仓期间按 15 分钟轮询，未接持续逐笔订阅。
- 前瞻目录的 `run.py daily` 核对完毕后，观察目录的 `watch.py close` 调用 sync、matched、controls_close。每个交易日向专用本地 SQLite 追加 8 套账户的信号、模拟委托、成交和必要的结算价。已平路径再与既有 Plus 归档逐笔核对。沿用工作站的本地 Paper 日志组件，使用单独身份和目录。未平路径在最终平仓之前只能核对可见成交和估值。已核验日的旧事件冲突时停止追加，不删除历史或手改游标。进程重启按相同输入重放。读取 `模拟账户/账户总览.md` 及 `模拟账户/账户.json`，日结账本和盘中观察分开。
- 风控仅输出研究预警，真实交易始终关闭。新仓检查覆盖数据缺口、手工暂停、账本不匹配、长假、信号过期、报价时效、单手预算和已有敞口。预算检查仅验证最低一手，最终手数与连亏减半仍由原分配器计算。暂停标志为观察目录下的 `暂停新仓`，存在时所有新开机会标记 MANUAL_HALT，冻结研究仍如实记录。即使暂停，也要核查持仓可卖深度、隔夜与到期。C 的 10% 暴露仅作预警。按买一估值未扣未来退出成本，盘口不足或过期时不可用。无实时经纪商订单、撤单或行权管理能力。
- 对账或行情异常必须保留原始证据并标记待核验。不要把演练、补报或程序健康视为自然信号。账户投影可以从既有核验数据重算；账本只允许相同前缀。停用附加检查不会回滚原冻结进度，也不得改变正式运行账户。

隔离演练按原 12 个交易日归档核对 8 套账户。演练账本单独保存，仅在临时副本中测试前缀冲突。运行以下命令复核。

```sh
services/quant-api/.venv/bin/python scripts/run_research.py scripts/research/oeb_forward_audit.py
```
