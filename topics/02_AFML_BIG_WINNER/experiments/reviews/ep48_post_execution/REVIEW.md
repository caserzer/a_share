# EP48 执行结果评审与后续研究方向评估

**2026-12-01（北京时间）复核更新。** 本评审核对了 EP48 第 2 版的 58 本分段人民币日线模拟账、M2 逐日对账的七个状态与六次切换，以及 M1、S1 诊断结果。582 项交付指纹通过校验。主挑战账户 B 在十袖单账中给通过流动性过滤的 Alpha101 头部股预留席位，其余席位由 Ridge 补足。主参照 M2 在同一券商账户内分别运行 70% Ridge 与 30% H5 两条腿。[执行报告](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/REPORT.md) · [第 2 版登记](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [第 1 版预审](../ep48_registration_v1/REVIEW.md) · [对账验收](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/F0/bridge_gate.csv)

## 总体裁决与定位

| 评估维度 | 结论摘要 | 关键实测依据 |
|---|---|---|
| **预注册提名** | **B 未获历史提名** | 2,000 万元主账 67 个完整月，B−M2 为 −1.41 bp/月，95% 区间 [−21.08, +15.01]。登记要求均值 ≥0、下界 >−5。均值离门槛较近，区间下界仍差 **16.08 bp/月**。[判定文件](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/decision.json) |
| **单账融合修复度** | **收回线性融合与双腿账之间平均差距的 94.76%** | 同一批 EP48 配对月份中，B_lin 落后 M2 26.90 bp/月，B 相对 B_lin 收回 25.50 bp/月。94.76% 按未舍入均值之比计算，仅描述本段历史。[逐月配对](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/paired_months.csv) |
| **Amihud 门控** | **指定单账中的历史增量为正** | B−B_unfilt 为 +10.17 bp/月，95% 区间 [+2.54, +19.44]。B 相对半程接力的全期区间跨零。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv) |
| **500 万元容量** | **B 与 M2 均未突破瓶颈** | B 两段全计划成交率为 86.17%、85.81%，M2 为 85.80%、86.18%。两者在四个实测本金档中，最低均到 1,000 万元才两段同时达到 90%。[规模门槛](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/capacity.csv) |
| **后续研究** | **双腿账可提出独立观察方案，500 万元可检验席位浓缩** | 现有成交率和风险排名支持进一步观察。新增候选的前瞻资格、浓缩后的成交率和费用，都需各自验证。 |

---

## 一、单账融合改善来自哪些比较

### 离散切分与流动性过滤

在 2,000 万元模拟账上，B−B_lin 为 **+25.50 bp/月**，95% 区间 [+6.18, +49.38]，各段各删最有利的三个月后，合并月差仍为 +5.00 bp。按完整月成对抽取日收益重算，主动 IR 差为 +0.504，区间 [+0.275, +0.764]。月均收益差可拆为以下两个相邻比较。[风险指标配对区间](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/risk_intervals.csv) · [分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv)

- **离散头部切分。** B_unfilt−B_lin 为 +15.32 bp/月。第二段为 +45.18，区间 [+5.54, +102.27]；全期区间为 [−4.33, +38.30]，删强月后为 −3.99。头部集中可能在第二段比全池秩平均更有利，其跨段稳定性仍待验证。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv)
- **Amihud 门控。** B−B_unfilt 为 **+10.17 bp/月**，全期区间 [+2.54, +19.44]，删强月后为 +3.19，第二段为 +20.54。在同一调仓前库存和现金上切换过滤，2,862 次 Alpha 通道拒绝中有 253 次同股仍由 Ridge 入选。被拒集合后五日相对共同池的毛收益两段为 −34.60、−36.65 bp；在两边均有观测的同一信号日，替补集合后五日毛收益分别比被拒集合高 +27.79、+63.47 bp。前者比较账户费后表现，后两项帮助定位门控影响了哪些股票。[门控计数](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/M1_gate_counts.csv) · [窗口收益](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/M1_windows.csv) · [第一段配对日](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/M1_paired_dates_seg1.csv) · [第二段配对日](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/M1_paired_dates_seg2.csv)

### 入场过滤与半程接力

B_exit5 在 e+4 收盘绑定候选，e+5 起提交卖单，卖款确认后最早 e+6 开盘买入。2,033 笔预封买单成交 2,031 笔。B_exit5−B_unfilt 为 +5.64 bp/月，区间 [−0.12, +10.33]。B−B_exit5 在第二段为 +11.00，区间 [+2.55, +24.10]；全期为 **+4.54 bp/月，区间 [−1.59, +12.80]，删强月后 −1.57**。[接力核验](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/relay_checks.csv) · [分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv)

按相同月份和期初本金拆账，B 领先接力账的费前差为 **+4.33 bp/月**，少付费用贡献 **+0.20 bp/月**，未舍入值合计为 +4.54。持仓、换手和等待期间的现金暴露均随规则改变。等待到下一开盘是登记时为避免使用当开成交结果再选股而设的规则，其单独成本仍未知。[逐月毛收益、费用与净收益](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/months.csv) · [接力时钟登记](../../pending/48_ridge_alpha101_liquidity_fusion/README.md)

### Amihud 与纯成交额门控

在共同合资格截面内，将 Amihud 排名最低三分之二改为成交额倒数排名最低三分之二，500 万元和 2,000 万元的费后月差分别为 **−5.82 bp**（区间 [−10.41, −1.31]）和 **−5.76 bp**（区间 [−11.69, −0.51]）。两种资金规模共用同一段行情。结果支持在这套单账中保留 Amihud 作为对照基准；其绝对收益分子不区分上涨与下跌，盘口承接深度也未在这里观测。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv) · [EP47 分层研究](../../pending/47_ridge_liquidity_csi300/execution_r2/REPORT.md)

---

## 二、主检验与成交门槛为何仍有差距

### 1. 第二段的收益差与持有周期
第二段 18 个完整月中，B−M2 为 **−13.01 bp/月**，区间 **[−70.76, +32.81]**。两账同时改变了入选证券、资金权重、过滤和持有周期，这个对比只能给出它们的合计影响。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv)

- M2 的 H5 卫星腿为五袖、五日轮换。第二段 2,000 万元独立 H5_T10 单腿净收益 +61.69%，实现 β 为 1.189；M2 净收益 +33.42%、β 为 0.776，B 净收益 +29.69%、β 为 0.718。[账户明细](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/accounts.csv) · [风险与 β](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/risk.csv)
- B 的十日轮换中，纯 Alpha 席位入选目标在第一段前／后五日的平均毛收益为 +17.48／+0.36 bp，第二段为 +84.20／+47.11 bp。这些数字来自可观察的复权开盘价格，按信号日期等权。后半程收益减弱支持检验持有周期错配；其对实际资金收益差的独立贡献仍待同持仓、同权重的对照测量。[窗口收益](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/M1_windows.csv) · [窗口计算](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/code/mechanism48.py)

### 2. 500 万元账户的整手约束
B 的全计划成交率第一段比 M2 高约 0.37 个百分点，第二段低约 0.37 个百分点。下表按第一段的实际券商净订单汇总，单席预算按初始本金及约 29 席示意。[账户明细](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/accounts.csv)

| 500 万元第一段账户 | 内部结构与单席名义预算 | 平均持股数 | 计划净额（亿元） | 整手舍弃残差（万元） | 残差 / 计划 | 最低佣金触发率 | 全计划成交率 |
|---|---|---:|---:|---:|---:|---:|---:|
| `A`（纯 Ridge） | `10 袖 × 29 席` ≈ **1.72 万元/席** | 79.8 | 6.23 | 5,785 | 9.28% | 43.20% | 89.76% |
| `B_lin`（线性融合） | `10 袖 × 29 席` ≈ **1.72 万元/席** | 93.0 | 6.56 | 5,976 | 9.12% | 57.39% | **90.46%** |
| **`B`（离散切分单账）** | `10 袖 × 29 席` ≈ **1.72 万元/席** | **89.7** | **5.61** | **7,331** | **13.06%** | 51.32% | **86.17%** |
| `M2`（70/30 双子账） | Ridge **1.21 万/席**；**H5 3.00 万/席** | 100.3 | 8.03 | 10,836 | 13.50% | 68.16% | 85.80% |

- **席位预算。** 500 万元的十袖单账按每袖 29 席计算，初始约 1.72 万元/席。M2 的 H5 腿用 150 万元分五袖、每袖十席，为 3.00 万元/席。相同的 1.72 万元初始预算下，B_lin 的两段成交率达到 **90.46%、92.66%**，已经跨线。预算、所选股价和同股净订单大小需一起观察。[账户明细](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/accounts.csv)
- **残差集中在哪些订单。** 第一段 B 比 A 多出 **1,545.97 万元**整手残差。按开盘价与板块将两条路径的逐单残差分组相减，非科创板且股价 ≥100 元占 **1,269.78 万元（82.1%）**，全部科创板占 **138.28 万元（8.9%）**，其余非科创板占 137.91 万元。高价非科创板订单贡献了大部分差额；证券选择、净单大小和此前库存对差额各占多少仍未拆开。[B 逐单表](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/books/B/5000000/1/order_stages.parquet) · [A 逐单表](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/books/A/5000000/1/order_stages.parquet) · [板块主档](../../pending/47_ridge_liquidity_csi300/execution_r2/sources/ep46_followup_v2/sources/stock_basic.parquet)
- **1,000 万元档。** M2 两段全计划成交率为 **92.01%、92.70%**，B 为 **92.52%、91.95%**。该档也是 B 与 M2 两段均达标的最低实测档；500 万至 1,000 万元之间的精确临界值仍未知。[各档位及分母](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/capacity.csv) · [账户明细](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/accounts.csv)

---

## 三、后续研究优先级

这 67 个完整月已用于假说发现和机制比较。后续优先级综合考虑现有结果、尚待回答的问题，以及继续使用同一历史窗口的局限。

### P0　以 M2 为冻结参照，单列 M2_liq 的前瞻观察提案

在 29 组账户与本金配置中，2,000 万元 M2_liq 的主动 IR **1.505** 最高、年化跟踪误差 **8.28%** 最低。最深相对回撤 **−11.74%** 排第二，同档严格 Top10、空席留现版本为 **−11.33%**。[各配置风险排名](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/risk.csv)

M2_liq−M2 在 200、500、1,000、2,000 万元档的月差分别为 +5.40、+4.78、+1.08、+2.10 bp。四个区间均跨零，各段各删最有利的三个月后，四个合并值均转负。达到成交门槛和历史风险排名靠前，足以支持提出观察方案；EP48 的预注册裁决仅针对 B，前瞻尚未启动。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv) · [登记裁决](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/decision.json)

若单独立项，应先冻结比较规则并独立盘前签收。EP46 的 R1 六账已有自己的前瞻登记；M4 的 65%／75% 带宽来自另一条 68 月连续资金账，较连续漂移月增量为 +4.13 bp，区间 [−3.65, +14.57]。叠加带宽调权需另列对照。[EP46 后续执行报告](../../pending/46_forward_ridge_alpha101_h10/followup_v2/REPORT.md)

### P1　将缩减席位作为 500 万元容量假说

要检验的问题是，同档本金下减少席位，能否让 B 或双腿账户两段均达到 90% 全计划成交率，同时保住费后收益。B_lin 的实测结果已排除“所有账户都必须达到 3.3 万–4.0 万元/席”的通用下限。

两种可另行登记的设计各自改变了不同的执行条件。

1. **隔日五袖 Ridge 加每日五袖 Liq-H5。** Ridge 维持十日持有，每两日轮换一袖，每袖 15 席；H5 维持五日持有，每日轮换一袖，每袖 6 席。500 万元按 70/30 分配时，名义预算分别为 4.67 万和 5.00 万元/席。成交率能否达到 93%–95%、最低佣金触发率能否低于 20%，均待回放。还需同时比较各段费后收益、集中度和跟踪误差。
2. **共享现金池的异周期单账。** Alpha 席位五日到期后续接合格 H5，Ridge 席位十日到期。共享资金会改变两类席位的可用预算和订单大小，需与独立分配腿预算的 M2_liq 成对比较，才能判断账户表现是否接近。

### P2　把 Amihud 作为独立 H5 单腿实验的候选过滤条件

当前最充分的证据来自指定十袖单账中 B−B_unfilt 的正增量，以及两档本金下与纯 ADV 的成对比较。若推广到独立 H5 单腿，宜冻结同一份 H5 分数、持有周期、券商和预算，直接比较启用与关闭过滤的两账。EP47 的后五日分层结果是提出该假说的依据。[分段区间与删月结果](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/comparisons.csv) · [EP47 执行报告](../../pending/47_ridge_liquidity_csi300/execution_r2/REPORT.md)

### 暂缓继续搜索的变体

- **半程接力。** 全期区间跨零且删强月后 B−B_exit5 转负，可暂缓在同一窗口继续调试。等待成本与持有期效应仍是开放问题。
- **纯 ADV 替代门控。** 两个资金档的配对区间均支持在已测单账中优先采用 Amihud，纯 ADV 可保留作对照。
- **全池线性融合及空席留现。** 本轮 B 相对线性融合取得了明确的费后改善，保留 B_lin 作为收益与成交率基线即可。EP46 的空席留现设计有现金和 β 暴露变化，继续在相同月份搜索门槛的优先级较低。
