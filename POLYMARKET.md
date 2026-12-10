# Polymarket 预测量化系统 (paper trading)

每天在 Polymarket 上做大量小额预测（模拟盘，不动真钱），按真实结果结算，统计哪个**板块 × 策略 × 时间窗口**收益率最高。

## 组成

| 文件 | 作用 |
|---|---|
| `polymarket/api.py` | 读 Polymarket 公开 API（无需密钥）：市场列表、历史价格 |
| `polymarket/model.py` | 市场解析、板块分类（Crypto/Sports/Esports/Politics/Economy/Weather/Tech/Culture + 子板块）、真实 taker 手续费 |
| `polymarket/strategies.py` | 12 个简单透明的策略：买热门(分价位)、买冷门、买 longshot、只买 No / 只买 Yes、24h 动量 / 反转、抛硬币基准 |
| `polymarket/backtest.py` | 历史回测：在已结算市场上，模拟开赛/截止前 1/6/24/72 小时下注，含滑点+手续费；前 2/3 天选策略、后 1/3 天做样本外验证 |
| `polymarket/charts.py` | 每日盈利图表：账户价值曲线、各板块/各策略收益率 → `data/paper/charts/` |
| `polymarket/paper.py` | 每日模拟盘：结算到期的注 → 下今天的注（默认 $1,000 模拟资金，每天最多 100 注，每注 = 权益的 0.2%（约 $2，不足 5 股最小下单量时补到 5 股），按真实盘口逐档成交）→ 生成报告 |

## 用法

```bash
pip install -r requirements.txt
python -m polymarket.backtest --days 45      # 回测 -> data/backtest/report.md
python -m polymarket.paper run               # 每日运行（首次运行创建 $1,000 账户，--bankroll 可改） -> data/paper/report.md
```

`paper run` 的选注逻辑（规则见 `polymarket/rules.py`，依据见 `data/backtest/analysis.md`）：50% 给核心规则（政治热门 55–95¢，截止前 3–48 小时），25% 给观察规则（美国联赛冷门、加密远期买 No、经济买 No），其余随机探索所有基础策略，持续积累数据。

## 定价假设（尽量贴近真实）
- 模拟盘：按下单时真实订单簿逐档吃单（最多比最优卖价高 2¢，吃不满就少买），价差 > 5¢ 的市场不碰。
- 回测：历史小时价 + 1¢ 滑点。
- 手续费：按每个市场自己的 `feeSchedule`，公式 `C·p·rate·(p(1−p))^exponent`（体育/加密市场收 taker 费，很多政治市场免费）。公式未能对照官方文档页再次核实。
- 同一事件最多取 2 个市场，降低相关性。

## 怎么看结果
- `roi` = 总盈亏 / 总下注；`t_stat` ≈ ROI / 标准误。**|t| < 2 基本是噪音**，单个子板块几十注的高 ROI 不可信。
- 看回测报告第 7 节“样本外”：训练期挑出的组合在测试期还赚钱，才更可能是真实优势。
- 模拟盘跑满 2–4 周后，对比回测结论。

## 局限
- 只是模拟盘，没有接入真实下单（需要钱包私钥，且 Polymarket 在部分国家/地区受限，请先确认当地是否允许）。
- 历史价格是小时级“中间价”，不是逐笔盘口；流动性差的市场实际成交会更差。

## 回测里踩过的坑（已修正）
第一版回测按市场**最终**成交量挑市场。冷门爆冷的市场事后会吸引大量成交，所以这等于偷看了结果：抛硬币基准都“赚钱”，买冷门看起来年化惊人。按成交量分组一查，冷门策略的收益率从低成交量组的 −4% 一路升到高成交量组的 +67%。现在改为在每个事件里随机挑市场，成交量门槛也降到 $300。有偏的旧结果留在 `data/backtest_biased_v1/` 作对照，**不要据此下注**。
