# M2_liq 独立复现说明

## 算法概述

M2_liq 是一个沪深 300 指数增强策略。每天收盘后，它对当时符合条件的成分股问两个问题：从次日开盘算起，哪些股票在未来十个交易日可能排在前列？哪些股票在未来五个交易日可能排在前列，而且有足够的流动性可以买入？两个模型各自产生一份排名，用各自的资金买入看好的股票。策略试图通过**持有哪些股票、各持有多少**来获得相对沪深 300 全收益指数的超额收益。

| 决策 | 十日组合 · Ridge78 | 五日组合 · Alpha101 |
|---|---|---|
| 排名依据 | 用历史周度样本学习 78 项价格、成交和指数特征与随后十日收益排名的关系。每季度更新一次系数，每天代入最新特征评分。 | 每季度从 101 个因子中挑出 40 个候选并拟合系数。每天根据指数涨跌、波动、上涨家数占比及个股收益分散程度，找出市场状态相似的历史日，选取在这些日子里排序能力较强的 10 项因子评分。 |
| 如何选股 | 每批目标席位约为当日联合股票池的十分之一。原持仓若仍在保留范围内可续持，再按排名补足。 | 每批最多 10 席。用近 20 日每百万元成交额对应的绝对收益率衡量流动性，只在通过门槛的股票中续持或按排名递补；合格股不足时留现金。 |
| 如何分配资金 | 初始资金的 70%，均分成 10 批，错开建仓，每批按十个交易日轮换。 | 初始资金的 30%，均分成 5 批，错开建仓，每批按五个交易日轮换。 |

**从排名到持仓。** 正常轮换时，每天各轮到一批十日资金和一批五日资金。两批资金都在信号日收盘后确定目标股票，到下一交易日开盘时，再按各自可用现金和持仓计算买卖数量。同一只股票可以被两边同时选中，也可能一边买、另一边卖；券商账户按股票合并当日买卖需求，只对净额下单。开盘能否成交、整手限制和费用共同决定实际持仓。

**市场状态影响五日组合用哪些因子选股。** 即使市场波动上升，或上涨股票占比下降，两条腿仍按各自的轮换周期运行。70/30 只规定起始资金，此后两边各自承担盈亏、滚动使用现金，实际资金占比随净值变化。

复现者可从自有行情重训，也可直接加载同目录的[历史参数](M2_liq_parameters.json)，在自有因子矩阵上复算分数。该 JSON 含联合样本实际用到的 23 个季度（`2021Q1`–`2026Q3`）每季 78 维 Ridge 变换与系数、40 维 H5 候选模型，以及 `2021-01-08`–`2026-09-30` 共 1,389 个信号日逐日选中的 10 项因子（不含季度候选的 `sign(hist)`、四维状态标准化均值/标准差、`2026Q4` 参数及历史日度 IC 序列）。复现该区间可直接读取每日 10 项因子；若扩展至区间外日期或换源重选状态因子，须从 2017 年起按第 3–4 节跑通完整 Alpha101、日度 IC 与状态序列。文中指向本仓库其他目录的链接仅供仓内逐表对账，所有算法规则均以本文正文为准；第 7 节给出跨环境自检代码、快照验收锚点与异机异源近似复现判据。

## 1. 数据、时间和样本

| 输入 | 最低字段和口径 |
|---|---|
| 日历与证券主表 | 使用沪深交易日，2017-01-03 为索引 0。证券键形如 `SH600000`、`SZ000001`。交易板块（`主板`/`创业板`/`科创板`）、上市日、退市日均按历史证券身份处理。用代码、历史代码区间及元数据映射到唯一证券 ID，多解或缺行情时留缺。 |
| 每证券每交易日行情 | 前复权开高低收、未复权开高低收，元/股。**前复权价须由未复权价乘/除以双精度等比复权因子生成，全程保留浮点精度，不得使用四舍五入到分/厘的前复权报价或减法前复权**（原实现以未复权价除以按日向后延用的新浪前复权除数，首因子生效日前置缺，连续代码变更须满足重叠期因子步长比恒定；换源可用 `未复权价 × 当日累计复权因子 / 期末累计复权因子` 等价替代，后续比率特征对常数缩放不变）。成交量为股，成交额为人民币元，换手率取同一历史供应口径（全历史统一用比例或百分数，相对均值比值相同）。对冲突标志为真的字段置缺，非正价格（`<=0`）置缺；零成交量/额/换手率在第 2 节保留原值，在第 3 节公式引擎中置缺。 |
| 指数与成员 | 特征使用沪深 300 价格指数 `000300.SH` 收盘，风险评价使用沪深 300 全收益指数 `H00300.CSI` 收盘。原实验每周五（节假日取当周最后交易日）查询历史成分快照（含查询信号日、`updateDate` 和成分），要求更新日不晚于信号日、同更新日多份快照一致，按更新日把整组成分向后延用到下一快照，新纳入日之前不得参与横截面。异源复现可直接采用中证官方进出日或主流供应商日度历史成分（生效日前不得提前入池），单日样本数与原快照相差数只属正常口径差异。 |
| 市值与行业 | 历史逐日总市值 `total_mv`（万元）乘 10,000；同证券同交易日重复取首条，不跨日填充。需要申万旧版（2014 版）和新版（2021 版）L1/L2/L3 成员区间、旧版 L2 到 L1 的父级关系。 |
| 流动性与开盘交易 | 供应商日交易状态（须统一映射为 `1`=正常交易、`0`=全日停牌、缺失=未知）、开盘状态、停复牌类型及时间、交易所当日涨/跌停价。日级停牌过滤与开盘可成交判定分别计算。 |
| 权益事件 | 实施状态（仅取已实施，`div_proc='实施'`）、实施公告日、登记日、除权日、每股税前现金、送转股比例、派息日、红股上市日、配股除权日、换股比例及上市日。多方案时还用中小股东实施条款、除权日官方昨收参考价和涨跌停参考价。 |

令 `t` 为信号日索引，`i=t+1` 为入场索引。所有滞后、滚窗、到期、近邻都按交易日推进；缺一天保留一个缺值格，不压缩成该股的「最近有效报价」。窗口含当天。信号只消费 `t` 收盘及以前可得的观测。标签和市场状态所用的前复权历史序列应采用同一冻结快照。股票数量、交易费用和净值采用未复权人民币行情。给历史再现换供应商时，先核对成员、复权、停牌及公司行动，再比较模型系数。

**三个截面影响结果。**

1. 周度训练按 `W-FRI` 分组取当周最后一个实际交易日。若样本最后一日为周一至周四，去掉最后一组。用该周快照内股票，要求最近 60 格前复权收盘均非缺失且至少 63/78 个特征有效。
2. 日度打分用当日成分，最近 61 格前复权收盘均为正，`C[t−5]/C[t−60] != 1` 且 `C[t]/C[t−5] != 1`，至少 63/78 个特征有限。历史日度特征总计 660,508 行，2017-04-06 至 2026-10-09。Alpha 公式内部的横截面算子先在当日**全体成分**上计算；H5 模型输入的截面标准化再用此处的**日度打分池**。每只股票的纯时间序列允许使用入指前行情。
3. EP48 使用 Ridge 和 H5 均有有限分数的联合池 `U_t`。历史 Ridge 保留 EP42 已发布的日度评分键，EP44 已核验在其覆盖日期两套资格键相同。历史联合信号日为 2021-01-08 至 2026-09-30，连续 1,389 个交易日；对应开盘索引 979 至 2367。最后一个入场键为 2026-10-08。之后的 H5 单腿评分不延长联合池，已有持仓仍继续估值和处理到期（因第 6 节要求 `i+h<=b`，第二段终点 `2026-10-12` 前最后 5 个交易日本就不开新仓，独立复现时是否延长 `2026-09-30` 后的日度评分不影响两段账户净值）。两腿以 `(signal_date,instrument,entry_idx)` 一对一内连接，流动性以 `(signal_date,instrument)` 左连接；缺流动性仍保留在排序分母。

原始行情发布清单、源文件摘要和账户输入摘要可用来区分算法误差与数据版本差异。[行情与成分快照清单](../36_csi300_alpha_discovery_and_index_enhancement/outputs/manifests/data_snapshot.json) · [日历](../44_alpha_r1_daily_pit/outputs/account_summary/calendar_300.csv) · [账户输入 SHA-256](execution_r2/results/F0/input_hashes.sha256)

## 2. Ridge78 的 78 个输入

记 `C,H,L` 为个股前复权收、高、低，`I` 为指数收盘，`R[t]=C[t]/C[t−1]−1`，`RI` 为对应指数日收益。`mean_n,max_n,min_n,sd0_n` 取最近 n 格，须全窗有效，`sd0` 除以 n。金额、量、换手率沿用原始字段。分母为零或非有限的结果置缺。下表按参数文件的列顺序生成，花括号、下标均展开为实际列名，合计 40+6+2+30。

| 列名及展开次序 | 定义 |
|---|---|
| 对 k=0,…,19，依次 `ret_lag{k}`、`xsret_lag{k}` | `R[t−k]`；以及 `(R[t−k]−μ)/σ`。μ、σ 是 t−k 当日成分中有效股票收益的等权均值和总体标准差，至少 100 只。该股在滞后日非成分时横截面项缺失。周训练要求 σ>1e−12；日度实现直接除以 σ，再排除非有限值。 |
| `mom1,mom3,mom5,mom10,mom20,mom60` | 对 h=1,3,5,10,20,60，`C[t]/C[t−h]−1`。 |
| `seg2_5,seg6_20` | `C[t−1]/C[t−5]−1`，`C[t−5]/C[t−20]−1`。 |
| 依次对 h=5,20,60 展开下列十项 | 每个 h 先完成全部十项，再处理下一个 h。 |
| `vol{h},amp{h}` | `sd0_h(R)`，`mean_h(H/L−1)`。 |
| `dd{h},pos{h}` | `C[t]/max_h(C)−1`，`(C[t]−min_h(L))/(max_h(H)−min_h(L))`。 |
| `volume_rel{h},money_rel{h},turnover_rel{h}` | 各自 `X[t]/mean_h(X)`。 |
| `market_mom{h},market_vol{h},market_dd{h}` | `I[t]/I[t−h]−1`，`sd0_h(RI)`，`I[t]/max_h(I)−1`；同一日复制给全部股票。 |

**训练与打分。** 十日标签 `h10=Oq[t+11]/Oq[t+1]−1`，其中 Oq 为前复权开盘，任一端缺价则无标签，到期日为 t+11。先在完整周度成分的有限标签上计算总体 z 分数（至少 100 个，标准差 >1e−12），只保留具备该 z 分数且特征合格的行。在保留行内按周重新计算 `y=rank_avg(h10)/(N+1)−0.5`，小收益秩小，并列取平均。z 分数仅用于训练资格。

每个自然季度 Q 的训练集为所有信号和标签到期日均严格早于 Q 首日的周度行，等权展开，每日预测复用该季参数。每列以训练中位数填缺，全缺列取 0；在填补后计算训练均值 μ 及总体标准差 σ，σ<1e−12 置 1。标准化 `x=(填补后的特征−μ)/σ`。拟合 `min Σ(y−a−x·β)² + 10Σβ²`，自由截距不受罚。每日用同一组填充值、μ、σ、β、a 得 `A=a+x·β`，大分优先。首季 2021Q1 的训练始于 2017-04-07，有 189 个周度截面、52,724 行，最晚标签到期日 2020-12-28。[周训练与日评分实现](../47_ridge_liquidity_csi300/execution_r2/code/models47.py) · [季度行数](../47_ridge_liquidity_csi300/execution_r2/results/folds_300.csv)

## 3. Alpha101 原始因子与算子

附录 A 给出逐项表达式。`open,high,low,close` 为未复权价，`returns` 为前复权收盘日收益；`volume` 为股数，`vwap=money/volume`，`advN=mean_N(money)` 单位是元/日。开高低收、成交额、股数和 VWAP 在公式引擎中仅保留正值。`cap` 为人民币总市值。运算使用双精度，最终输出仅保留当日成员、有限且可用 float32 表示的值，转为 float32。统一计算 101 项，历史 `alpha096` 全缺，后续有效候选规则会自然排除它。[沪深 300 覆盖统计](../44_alpha_r1_daily_pit/outputs/features/alpha101/registry_300.csv)

- `rank(x)` 在当日成员有效值中升序取平均秩，除以有效数。`scale(x)` 除以同一截面 |x| 之和，分母为 0 则缺失。`indneutralize(x,g)` 减去当日成员同业有效值等权均值（同业仅 1 只有效股时结果为 0）；组不明置缺。`IndClass.sector/industry/subindustry` 对应申万 L1/L2/L3，2021 年 11 月及以前用旧版（L1 由 L2 父级补出），2022 年 1 月起用新版，2021 年 12 月均缺。区间严格 `in_date < t < out_date`，结束日期空则无上界，同时存在冲突分类作缺失。
- 窗长或滞后为小数时向下取整。`delay(x,n)` 为 x[t−n]，`delta(x,n)` 为 x[t]−x[t−n]。`sum,product,ts_min,ts_max,stddev` 分别为滚动和、积、极小、极大和样本标准差（除以 n−1）。`min/max(x,数值)` 同滚动极值；两侧都是矩阵时执行逐元素 `np.minimum`/`np.maximum`（任一侧缺失则结果缺失，不跳过缺失值）。时间窗（含双序列配对窗口）均需完整有效观测。
- `ts_rank` 是窗口末值在本窗的平均百分位秩（最小为 1/n，并列取平均秩除以 n）；`ts_argmax,ts_argmin` 返回首个极值在窗口中的位置，最老为 1。`decay_linear` 从旧到新用 1 至 n 的归一化权重。`correlation,covariance` 按同股同窗配对且要求窗内两列每格同时有效，协方差用样本分母（除以 n−1），相关要求两列各自滚动极差大于零，再截到 [−1,1]。
- `log` 为正值的自然对数；`abs,sign` 按元素计算。运算符优先级从高到低为：括号与函数调用、一元负号 `-`、幂 `^`（右结合）、乘除 `* /`（左结合）、加减 `+ -`（左结合）、比较 `< > ==`、逻辑或 `||`、三元条件 `cond ? x : y`（右结合）。`SignedPower(x,a)` 实际执行普通实数幂 `np.power(x,a)`。除法、幂的非有限结果置缺。比较及逻辑或 `||` 仅在两端有限时输出浮点 0.0 或 1.0（`||` 以非零为真），任一端缺失则缺失；`cond ? x : y` 在 `cond` 缺失时缺失，`cond` 非零取 `x`、为零取 `y`（未选中分支的缺失不传染选中分支）。函数及字段名大小写不敏感。仓内参考实现见[公式解释器](../44_alpha_r1_daily_pit/alpha101/formula_engine.py)。

## 4. H5 的季度训练、每日状态选择与预测

1. **标签和 IC。** 在日度打分池计算 `h5=Oq[t+6]/Oq[t+1]−1`，到期 t+6。对每项原始 Alpha 和每个信号日，取当日有该因子且有标签的配对，至少 3 对。分别对两列取平均秩，求 Pearson 相关，即当日 Spearman IC；常数列记缺。用于回归的目标另在当天所有有限标签上取 `y=rank_avg(h5)/(n+1)−0.5`。
2. **截面变换。** 对每天、每个原始 Alpha 独立求 1%、99% 线性插值分位数，截尾后以有限值均值及样本标准差做 z 分数。某股缺值、截面全缺或标准差为零均填 z=0，结果存 float32。此步保持当日完整打分池，预测不需要未来标签。
3. **季度 40 项。** 用到期日严格早于季度首日、至少有一项有效 IC 的所有历史日，逐因子等权取有限日 IC 均值 `hist`，按 `abs(hist)` 递减取前 40 项。排除非有限，平局保持 `alpha001…alpha101` 顺序。用所有已成熟且 y 有效的日度股票行回归。取这 40 列 float32 z 后转 float64，以全训练行均值向量 `c` 居中得 X；`b=solve(XᵀX+10I, Xᵀ(y−ȳ))`。保存 40 个系数、c、ȳ。2021Q1 使用 248,846 行，最晚到期日 2020-12-31。
4. **四维状态。** `v=(I[t]/I[t−20]−1, sd0_20(RI), breadth, dispersion)`。breadth 为当日成分有效 R 中正收益占比，dispersion 是这些 R 的总体标准差。状态历史支持集从 2018-04-23 起且四维有限。季度标准化以「第 3 步已成熟且有 IC 的日期 ∩ 支持集」逐维计算均值和总体标准差，标准差 ≤1e−12 换 1。首季共有 652 个标准化日期。
5. **逐日十项。** 在信号日 t，从所有至少有一项 IC 且到期日 **≤t** 的日期中先取最近 60 个，再筛状态支持，不从更早处补齐。当前状态非有限或剩余不足 30 日时，取季候选的前 10 项。否则按标准化四维欧氏距离平方升序取最近 30 日，距离并列取较早日。每候选算 `mean_finite(IC[近邻])*sign(hist)`，降序取前 10；缺值排末，平局保持季度候选顺序。选中项回到季度候选的原顺序累加。
6. **输出。** 对每只股票 `S=ȳ+Σ选中项 (z_j−c_j) b_j`。只截取季度模型中 10 个系数，不重新拟合或按符号翻转 b。排序按 S 递减。首个信号日选出 `006,014,026,040,044,016,012,032,037,079`（均带 `alpha` 前缀）。可分别用[季度模型](../46_forward_ridge_alpha101_h10/execution_r2/results/folds_h5.parquet)和[逐日邻居日期](../46_forward_ridge_alpha101_h10/execution_r2/results/neighbors_h5.parquet)定位误差。

## 5. Amihud 门槛与目标持仓

记 P 为未复权收盘，F 为前复权收盘/P（此处的 F 依赖第 1 节未四舍五入的等比前复权价；若外部数据源仅提供四舍五入后的前复权价，须改用未舍入的累计复权因子作为 F，否则分位舍入误差会使下述 `1e−9` 判据失效）。`valid` 要求当天没有 `suspend_type=S` 记录（含盘中临时停牌）、供应商交易状态不为 0、P>0，且满足下列成交证据之一：成交额>0、股数>0、或成交额与股数均为 0 且开盘状态为 1。`amt=money/1e6` 的单位是百万元。普通日仅当 `abs(F[t]/F[t−1]−1)<1e−9` 时采用 `P[t]/P[t−1]−1`。先屏蔽供应商列出的除权日，再按第 6 节的实施状态过滤、去重与多方案消歧规则（不附加第 6 节的登记日、派息日与红股上市日顺序校验）提取除权前已公告方案重建 `TR=(P[t]*(1+每股送转数)+每股税前现金)/P[t−1]−1`。同日有效方案先分别合计现金和股比；无法消歧的事件和配股除权日的 TR 置缺。单一清洁分红源近似复现时，直接采用除权前已公告的实施分红送转条款即可。

`impact[t]=abs(TR[t])/amt[t]`，仅当 t−1、t 都 valid 且今日金额严格大于零时有效。`amihud20_raw` 为最近 20 个交易日的 impact 算术均值，至少 15 个有限值，整个日历最初 19 格强制缺失。值小表示较低价格冲击。

在 `U_t` 分别按 `(A 降序, instrument 降序)`、`(S 降序, instrument 降序)` 编连续唯一名次 r、q，从 1 起。令 N 为联合池人数。仅对有限的 Amihud 升序取**平均并列秩** u，n 为有限个数。`liq = (n>=30) 且 (3*u<=2*n)`，缺值为假。保留所有卡在边界且满足不等式的并列股。此门槛对 H5 的续持和新开均有效。

- **Ridge 到期轮换**取 K=⌊N/10⌋、L=min(N,⌈1.35K⌉)。按 r 保留当前子账户实际已上市持股中 r≤L 者，最多 K 只。再按全池 r 从头扫描，跳过已保留股，直至 K 席。K 为零则不开新仓。
- **H5 到期轮换**固定 K=10、L=min(N,max(10,⌈0.15N⌉))。按 q 留下实际持仓中 q≤L 且 liq 为真的股票，最多 10 只；从完整 q 排名开头依序补入通过 liq 且未保留的股票，允许 q>10。合格股不足十只时目标数可以少于十，单席预算分母仍为十。停牌、涨停、现金不足或零手发生在选股之后，当次不再向下补位。

例：N=292 时 Ridge 取 29 席，续持看前 40；H5 续持看前 44。若 n=291，平均秩 194 通过，194.5 被剔除。若 n=29，即便 H5 第一名也不通过，Ridge 排名照常生效。[联合池构建](execution_r2/code/f0.py)

## 6. 人民币账户与撮合顺序

**启动与轮换。** 独立运行两段闭区间 [2021-01-11, 2025-03-03]、[2025-03-03, 2026-10-12]，分别记起止交易日索引 a,b。每段重新以本金 V、零股票、零应收启动；重叠日期在前段是终点开盘，在后段是新账户的首日。子账户 p=0…9 各分 0.07V，h=10，本地相位=p；p=10…14 各分 0.06V，h=5，本地相位=p−10。200 万元对应每个十日子账户 14 万元、每个五日子账户 12 万元。初始分配之后，各自滚动使用实际现金及持仓，腿间不划款。现金利息为零。

每日开盘先处理到期换股、权益确认、红股上市，再计划交易。对每个子账户，所有 `pos>0 且 due<=i` 的股票先提交全量卖意向；包括先前因跌停未卖出的仓位。仅当有当日联合池、`phase=(i−a) mod h` 且 `i+h<=b`，才为该子账户运行第 5 节选股，对选中股覆盖原意向。其余子账户仍处理到期。持仓集合仅取该子账户已上市实股。开盘没有可用估价的目标记录为 unpriced，不能产生新的买单。历史四档八个账户均无此类目标。

**逐席预算。** 以下量均为该子账户，`C` 为当前可用现金、`P_j` 为开盘估价、`v_j=pos_j*P_j`。`f_b=0.0003+过户费率`，`f_s=f_b+印花税率`。选择阶段的计划金额可用 `(C+Σv+待上市股份开盘价值+应收股息)/K` 审计。实际提交的数量采用以下可出资预算：

- Ridge：令 locked 为有仓且「未到期或开盘不可卖」的股票，`L=Σv_locked`；`F=C+(1−f_s)Σv_到期且可卖`。令 `w=目标中可买且不在 locked 的只数/K`。每席金额 `T=min((F+L)/(1+f_b*w), F/(max(w,1e−12)*(1+f_b)))/K`。选中且 locked 的意向归零，其余选中股提交股数差 `T/P_j−pos_j`。
- H5：令 `S` 为非目标中已到期可卖的总值，`U` 为非目标中未到期或不可卖的总值。由 `T0=max(0,(C+Σv−U)/K)` 起算。对选中股置 `d_j=T−v_j`，预计余额起于 `C+S*(1−f_s)`，对可买的 d>0 减 `d*(1+f_b)`，对可卖的 d<0 减 `d*(1−f_s)`。若 T0 余额非负即取 T0，否则在 [0,T0] 二分 22 次，取最后可行下界。对所有选中股提交 `T/P_j−pos_j`。两腿均保留未选中到期股的初始卖意向。
- 账本以开盘已知价格和可交易性求数量。仅将开盘前确定的排名视作前一收盘可知；要对比收盘预先锁定数量的真实订单，应另行区分这两种执行时点。

**开盘成交。** 买卖共需满足原始开盘价和前复权开盘价为正、开盘状态为 1、涨停价>跌停价、交易日在上市至退市日闭区间内。另要求买入价 < 涨停价−1e−6，卖出价 > 跌停价+1e−6。成交价为当日未复权开盘价。该历史模型没有滑点或按成交量截单的参数。

开盘状态的原始构造以完整停牌事件日分区为前提。全部证券日初值为 1。按记录顺序逐条读取 `suspend_type='S'` 事件，时段为空视为开盘停牌（置 0）；非空按逗号拆为 `HH:MM-HH:MM`，只要任一区间满足「起点 ≤ `09:30` < 终点」即置 0；格式不可解析置缺；其余日内非开盘停牌事件保持原状态（同股同日多条非 1 结果按顺序覆盖）。最后与非缺的供应商日状态（`1`=正常、`0`=停牌）逐格比较，两者均已知且不相等时置缺。异源复现若直接具备开盘集合竞价可交易标志，映射为 `1`=可交易、其余非 `1` 即可。[开盘状态构造](../36_csi300_alpha_discovery_and_index_enhancement/src/execution_status.py)

1. 同一天同证券收集 15 个有符号股数差 δ，按方向可交易性分别截得 `B_p=max(δ_p,0)*can_buy`、`S_p=max(−δ_p,0)*can_sell`。B、S 为各自总和。内部对敲 `floor(min(B,S)+1e−9)` 股，分别按 B_p 和 S_p 比例分给买卖子账户，免券商费用。整数比例分摊统一先向下取整，余数按小数部分降序逐个补 1，并列取较小子账户编号。
2. 外部净意向 `D=B−S`。若净卖且 `−D>=全账户该股已上市股数−1e−7`，允许按全部持股卖清零股；否则 `n=floor(abs(D)+1e−9)`，主板/创业板取 100·floor(n/100)，科创板 n<200 取 0，达到 200 后按 1 股递增。恢复方向符号。外部股数按同方向各子账户对敲后剩余的正意向，用同一整数分摊法分配。实际净流入股数=内部买−内部卖+外部分配。
3. 每证券每开盘仅对外部净成交金额收费。非零单佣金双边万三、最低 5 元。过户费双边在 2022-04-29 前为 0.00002，此日起 0.00001；印花税仅卖方，2023-08-28 前为 0.001，此日起 0.0005。各项独立舍入到分 `floor(100*x+0.500000001)/100`。合计费用转为整数分，再按各子账户外部分配股数绝对值比例分摊。零外单费用为零。
4. 全部证券试清算后 `after_p=C_p−Σ(flow_pj*P_j+fee_pj)`。若有余额 <−1e−7，从原始现金出发重新试算。对亏空子账户先求 `spend=Σmax(δ_pj,0)*P_j`（此处对尚未乘 `can_buy` 的当前正意向求和，含开盘涨停但已生成正意向的目标股）。前三次调整将其全部 `δ_pj>0` 乘 `max(0,1+(after−5)/spend)`。从第四次起若有 `δ_pj>0` 且实际净流入 `flow_pj>0` 的买单，选已成交买额 `flow_pj*P_j` 最大的一笔（金额相同取证券代码字典序较大者），令 step=科创板 1、其他 100；从 `min(δ_pj,flow_pj)` 扣除 `step*max(1,ceil((−after+5)/(step*P_j)))`，下限 0。若无此买单，沿用比例缩减。每次重算内部对敲、净额、整手、费用。无正买意向可削且仍缺钱或 80 次试算均失败，报告数据/撮合异常。
5. 入账后对选中且仍有仓位的股票，若可卖，或为五日腿且原 due≤i，则更新 due=i+h；任何正成交流入也更新 due=i+h。其余到期但未成交的卖单下一日重试。仓位卖空归零时不清除原 `due` 值。股票保留整数，现金按各子账户单独核对。例：两个主板子账户同价 10 元各买 60 股，券商合并买 100 股，分配各 50 股；2024 年总费用 5.01 元，分得 2.51、2.50 元。

**公司行动与估值。** 仅采用已实施记录（`div_proc='实施'`），要求实施公告日期严格早于除权日；相同登记日、派息日、红股上市日、现金和股比的重复记录只算一次。公告较晚且其经济条款未被此前完全覆盖时记不确定。股比优先取 `stk_div`，否则用 `stk_bo_rate+stk_co_rate`，缺项按 0。多条方案先匹配除权前已公告文本中的中小股东现金标准（正则提取 `中小股东10派([0-9.]+)元` 后除以 10，绝对误差 ≤1e−8，须唯一）；仍有多解，比较全部相加及各单一方案推出的除权参考价 `(前收−现金)/(1+股比)` 与官方昨收（缺则取当日涨跌停价中点）。最小绝对价差须 ≤0.011 元且比次优至少小 1e−7，否则记未知。原实验另用副企业行动表交叉核对除权日，副表列出而主分红表未覆盖的除权日亦记未知；单一权威分红源独立复现时无需双表交叉。[权益条款消歧](../47_ridge_liquidity_csi300/execution_r2/code/actionterms47.py)

- 登记日收盘保存各子账户已上市持股；除权日开盘前按登记股数确认税前现金应收，送转股按 `floor(全账户登记股数*股比+1e−8)` 确认后分摊。红股在上市前计入待上市资产，上市日开盘前转为可交易实股并沿用该子账户在该证券上的原 `due`（若母仓仍在持有期 `due>i` 则随母仓同日到期；若母仓此前已到期卖出则原 `due<=i`，红股在上市当日开盘即作为到期仓位提交全量卖单）。派息日开盘交易完成后，应收转现金；派息日、上市日不在日历时用首个不早于该日的交易日。登记日必须早于除权日；有非零现金或股比的相应支付日、上市日须明确且不早于除权日。配股不认购。
- 全日停牌（S 且停牌时段为空）可用收盘序列前填最多 20 格补缺失开盘或收盘估价。除权日停牌且无原始收盘时，以 `(前一估值收盘−每股现金)/(1+股比)` 在可前填区间持续估值。估值补价不开放交易。持仓或待上市股缺可信估价、缺权益来源、遇无法消歧事件或有未解释的复权因子跳变（前填后相对变化绝对值 >1e−8）时中断本段。复牌显现的变化若已由停牌期间至复牌日的已知权益或配股解释则视为已覆盖。
- 两笔冻结换股为 `SH600837→SH601211`（0.62，2025-03-04 起桥接，03-17 上市）、`SH601989→SH600150`（0.1339，2025-09-05 起桥接，09-16 上市）。桥接期间旧股开收盘按新股相应价乘比例估值。上市日开盘前按全部旧实股数乘比例向下取整（加 1e−8），按旧仓权重分配后清除旧股，新股到期日取原新旧两者较晚者。
- 普通交易日用未复权收盘，段末在处理当日开盘成交后用未复权开盘估值。`NAV=Σ现金+Σ现金应收+Σ(已上市股数+待上市股数)*估价`。段末仍被阻卖的仓位保留在估值中。外部成交费已从现金扣除。开发核对入口为[计划和过账](execution_r2/code/account48.py)、[现金反馈](execution_r2/code/orders48.py)和[板块与券商规则](../47_ridge_liquidity_csi300/execution_r2/code/broker47.py)。

## 7. 运行与验收

下例是冻结模型的单日独立评分与跨环境自检实现，仅需 Python、NumPy、pandas 和同目录 `M2_liq_parameters.json`（无需本仓库任何其他文件）。`day` 是该信号日的合格截面，行索引为唯一 `instrument`，列含 78 项 Ridge 原始输入、当天入选的 10 项原始 Alpha（可通过 `factors` 覆写）和 `amihud20_raw`。Alpha 各列独立截尾并标准化，推理时只需传入入选十列。默认 `strict_rows=False` 允许异源复现时截面股票数与原快照 `joint_rows` 存在正常出入；同快照核对时传 `strict_rows=True`。自检避开了大规模全同向量矩阵乘的 BLAS 归约尾差，可在不同操作系统、CPU 架构与 NumPy 1.x/2.x 下一致通过。

```python
import json
import warnings
from pathlib import Path

import numpy as np
import pandas as pd

cfg = json.loads(Path("M2_liq_parameters.json").read_text(encoding="utf-8"))

def score_day(date, day, factors=None, strict_rows=False):
    assert day.index.is_unique
    ref = cfg["signals"].get(date)
    if strict_rows and ref is not None:
        assert len(day) == ref["joint_rows"]
    model = cfg["quarters"][str(pd.Timestamp(date).to_period("Q"))]
    m, h = model["ridge"], model["h5"]
    x = day[cfg["ridge_columns"]].to_numpy(dtype=float)
    x = (np.where(np.isfinite(x), x, m["median"]) - m["mean"]) / m["sd"]
    out = pd.DataFrame(index=day.index.rename("instrument"))
    out["A"] = x @ m["coef"] + m["intercept"]
    names = ref["factors"] if factors is None else list(factors)
    idx = [h["candidates"].index(k) for k in names]
    raw = day[names].to_numpy(dtype=float)
    ok = np.isfinite(raw) & (np.abs(raw) <= np.finfo("float32").max)
    raw = np.where(ok, raw, np.nan).astype("float32").astype(float)
    with warnings.catch_warnings():
        warnings.simplefilter("ignore", category=RuntimeWarning)
        lo, hi = np.nanquantile(raw, [0.01, 0.99], axis=0)
        clipped = np.clip(raw, lo, hi)
        sd = np.nanstd(clipped, axis=0, ddof=1)
        z = (clipped - np.nanmean(clipped, axis=0)) / np.where(sd > 0, sd, np.nan)
    z = np.nan_to_num(z).astype("float32")
    out["H5"] = (z - np.array(h["center"])[idx]) @ np.array(h["coefficients"])[idx] + h["target_mean"]
    for score, rank in [("A", "r"), ("H5", "q")]:
        order = out.sort_values([score, "instrument"], ascending=False).index
        out[rank] = pd.Series(np.arange(1, len(order) + 1), index=order)
    ami = day["amihud20_raw"].where(np.isfinite(day["amihud20_raw"]))
    out["ami_ok"] = (ami.count() >= 30) & (3 * ami.rank() <= 2 * ami.count())
    return out.sort_values("r")

# 1. 全缺失与零方差截面：验算参数读取、缺失回填与严格截面行数检查。
date = "2021-01-08"
ref = cfg["signals"][date]
n = ref["joint_rows"]
names = [f"TEST{i:03d}" for i in range(n)]
columns = cfg["ridge_columns"] + ref["factors"]
day = pd.DataFrame(0.0, index=names, columns=columns)
day[cfg["ridge_columns"]] = np.nan
day["amihud20_raw"] = np.arange(n, dtype=float)
actual = score_day(date, day, strict_rows=True)
np.testing.assert_allclose(actual["A"], -0.0048786572920457415, rtol=0, atol=1e-12)
np.testing.assert_allclose(actual["H5"], 5.15207010202759e-06, rtol=0, atol=1e-12)
assert actual["ami_ok"].sum() == 194

# 2. 异源变长非退化截面：验算 1%/99% 截尾标准化、精确零向量并列破平及流动性边界并列。
m21 = cfg["quarters"]["2021Q1"]["ridge"]
sub = pd.DataFrame(index=[f"S{i:02d}" for i in range(60)], columns=columns, dtype=float)
sub[cfg["ridge_columns"]] = m21["mean"] + np.linspace(-0.05, 0.05, 60)[:, None] * np.array(m21["sd"])
sub.loc[["S00", "S01"], cfg["ridge_columns"]] = m21["mean"]
sub[ref["factors"]] = np.outer(np.linspace(-2.0, 2.0, 60), np.arange(1, 11, dtype=float))
sub.loc[["S00", "S01"], ref["factors"]] = np.nan
sub["amihud20_raw"] = np.nan
sub.iloc[:30, sub.columns.get_loc("amihud20_raw")] = [float(min(i, 18)) if i <= 20 else float(i) for i in range(30)]
res = score_day(date, sub)
np.testing.assert_allclose(res[["A", "H5"]].loc["S59"], [-0.015047957239473663, 0.03170567878470311], rtol=0, atol=1e-12)
assert res.loc["S59", "r"] == 60 and res.loc["S59", "q"] == 1
assert res.loc["S01", "r"] < res.loc["S00", "r"] and res.loc["S01", "q"] < res.loc["S00", "q"]
assert res["ami_ok"].sum() == 21
```

**同快照精确核对与异机异源近似复现顺序。**

1. **逐日核对资格键、模型和名次。** 原快照首日（`2021-01-08`）联合池 292 只，H5 从高到低前三只为 SZ002602（0.034852844820844775）、SZ300122（0.032604848666065916）、SH601166（0.026962445522487062），SH600000 为 0.0035161972647241636；排名先于流动性过滤。末日（`2026-09-30`）296 只，联合池全期 407,372 行；H5 自身多两个信号日共 407,962 行。同快照不同机器复算时，Ridge 分数绝对误差通常 ≤1e−12，H5 分数因 float32 截尾标准化尾差建议按绝对误差 ≤1e−7（同库版本 ≤1e−10）比较。[每日联合池数量](execution_r2/results/F0/coverage.csv) · [H5 原始分数](../46_forward_ridge_alpha101_h10/execution_r2/results/scores_h5.parquet)
2. **用三层键核对账本：** 交易日×证券查外单，交易日×证券×子账户查分摊，交易日查现金、应收、持股市值和净值。200 万元首日未考虑现金缩减时十日腿每席约 14 万/29，五日腿每席约 12 万/10。内撮合、整手和 5 元起收在小资金账户均会改变结果。下表为原快照发布的账户锚点，每段本金独立；终值按分显示，费含该段全部外单。[账户原始精度](execution_r2/results/accounts.csv)
3. **风险指标口径：** 先在每段剔除最后一个开盘估值日，仅在普通收盘序列内计算相邻简单收益。以账户收益减同日 H00300 全收益为 active。全期串接两段内部有效日收益（999+389=1,388），IR=√252·mean(active)/sd₁(active)，TE=√252·sd₁(active)，beta=cov(账户,基准)/var(基准)。每段相对回撤取 min[(NAV/指数)/(NAV/指数的运行最大值)−1]，全期取两段较差值。全期 IR 随本金变化，2,000 万元为 1.505057，200 万元为 0.832598。[分段和全期风险](execution_r2/results/risk.csv)
4. **异机异源近似复现判据：** 换用外部商业或开源数据源（如 Tushare、Wind、RQData 等）在其他机器独立复现时，成分快照生效日、换手率股本分母、盘中停牌记录及分红公告文本会带来合理的截面边界微差，不应强求逐分对齐下表净值，建议依次检查四项结构性指标：(a) 因子引擎求值后 `alpha096` 全期无有效值，每日合格成分股稳定在约 280–300 只（与 `joint_rows` 差值通常在数只以内），`amihud20_raw` 有效股中通过 `ami_ok` 的比例稳定在约 2/3；(b) 加载 `M2_liq_parameters.json` 在自有行情上复算时，同日共有股票的 `A`、`H5` 分数相对下述首日等锚点的截面秩相关应显著为正（清洁同口径行情通常 >0.98；换源重训通常 >0.93）；(c) 全回测无因未舍入前复权缺失导致的 `ami_ok` 集体归零或复权因子跳变误中断；(d) 四档本金呈现一致的容量单调性——受整手截断与 5 元最低佣金影响，全期 IR 与资金使用率随本金从 200 万增至 2,000 万单调回升，两段累计超额方向、年化跟踪误差（约 8%–11%）及费用占本金比例与下表同量级。

| 本金（元） | 第一段期末 NAV | 第一段费用 | 第二段期末 NAV | 第二段费用 | 全期 IR |
|---:|---:|---:|---:|---:|---:|
| 2,000,000 | 2,638,504.73 | 273,565.92 | 2,371,217.42 | 102,220.51 | 0.832598 |
| 5,000,000 | 6,851,848.08 | 563,212.43 | 6,396,821.03 | 208,865.47 | 1.296201 |
| 10,000,000 | 13,593,775.38 | 1,110,345.86 | 13,144,884.71 | 431,602.36 | 1.427083 |
| 20,000,000 | 27,434,673.64 | 2,305,649.21 | 26,745,984.46 | 904,879.81 | 1.505057 |

**对照原始实现。** 有完整实验数据且已按上游布局安装时，在 EP48 目录运行以下命令重建联合池并重放四档账户。脚本写入 `execution_r2/results`，宜在独立工作副本中执行。所需材料包括 EP46 H5 分数、EP47 A 分数及流动性、EP36 私有日线和权益缓存等；约百余字节、首行是 `version https://git-lfs.github.com/spec/v1` 的文件是 Git LFS 指针，需先取得对应二进制对象。私有原始行情及供应商历史版本须自行取得。原运行 Python 3.11.12、NumPy 1.26.4、pandas 2.3.3、PyArrow 24.0.0。[运行环境](execution_r2/results/runtime.json)

```sh
python execution_r2/code/f0.py joint
python execution_r2/code/run_accounts.py registered M2_liq
```

## 附录 A · 101 个 Alpha 的完整表达式

以下是 EP44 在沪深 300 上实际求值的 `formulae.json`，保留原始常数、运算顺序和行业层级。运算和字段含义见第 3 节。需要机器读取时可直接取[原始公式 JSON](../44_alpha_r1_daily_pit/alpha101/formulae.json)。

### alpha001 – alpha010

```text
alpha001 = (rank(Ts_ArgMax(SignedPower(((returns < 0) ? stddev(returns, 20) : close), 2.), 5)) - 0.5)
alpha002 = (-1 * correlation(rank(delta(log(volume), 2)), rank(((close - open) / open)), 6))
alpha003 = (-1 * correlation(rank(open), rank(volume), 10))
alpha004 = (-1 * Ts_Rank(rank(low), 9))
alpha005 = (rank((open - (sum(vwap, 10) / 10))) * (-1 * abs(rank((close - vwap)))))
alpha006 = (-1 * correlation(open, volume, 10))
alpha007 = ((adv20 < volume) ? ((-1 * ts_rank(abs(delta(close, 7)), 60)) * sign(delta(close, 7))) : (-1 * 1))
alpha008 = (-1 * rank(((sum(open, 5) * sum(returns, 5)) - delay((sum(open, 5) * sum(returns, 5)), 10))))
alpha009 = ((0 < ts_min(delta(close, 1), 5)) ? delta(close, 1) : ((ts_max(delta(close, 1), 5) < 0) ? delta(close, 1) : (-1 * delta(close, 1))))
alpha010 = rank(((0 < ts_min(delta(close, 1), 4)) ? delta(close, 1) : ((ts_max(delta(close, 1), 4) < 0) ? delta(close, 1) : (-1 * delta(close, 1)))))
```

### alpha011 – alpha020

```text
alpha011 = ((rank(ts_max((vwap - close), 3)) + rank(ts_min((vwap - close), 3))) * rank(delta(volume, 3)))
alpha012 = (sign(delta(volume, 1)) * (-1 * delta(close, 1)))
alpha013 = (-1 * rank(covariance(rank(close), rank(volume), 5)))
alpha014 = ((-1 * rank(delta(returns, 3))) * correlation(open, volume, 10))
alpha015 = (-1 * sum(rank(correlation(rank(high), rank(volume), 3)), 3))
alpha016 = (-1 * rank(covariance(rank(high), rank(volume), 5)))
alpha017 = (((-1 * rank(ts_rank(close, 10))) * rank(delta(delta(close, 1), 1))) * rank(ts_rank((volume / adv20), 5)))
alpha018 = (-1 * rank(((stddev(abs((close - open)), 5) + (close - open)) + correlation(close, open, 10))))
alpha019 = ((-1 * sign(((close - delay(close, 7)) + delta(close, 7)))) * (1 + rank((1 + sum(returns, 250)))))
alpha020 = (((-1 * rank((open - delay(high, 1)))) * rank((open - delay(close, 1)))) * rank((open - delay(low, 1))))
```

### alpha021 – alpha030

```text
alpha021 = ((((sum(close, 8) / 8) + stddev(close, 8)) < (sum(close, 2) / 2)) ? (-1 * 1) : (((sum(close, 2) / 2) < ((sum(close, 8) / 8) - stddev(close, 8))) ? 1 : (((1 < (volume / adv20)) || ((volume / adv20) == 1)) ? 1 : (-1 * 1))))
alpha022 = (-1 * (delta(correlation(high, volume, 5), 5) * rank(stddev(close, 20))))
alpha023 = (((sum(high, 20) / 20) < high) ? (-1 * delta(high, 2)) : 0)
alpha024 = ((((delta((sum(close, 100) / 100), 100) / delay(close, 100)) < 0.05) || ((delta((sum(close, 100) / 100), 100) / delay(close, 100)) == 0.05)) ? (-1 * (close - ts_min(close, 100))) : (-1 * delta(close, 3)))
alpha025 = rank(((((-1 * returns) * adv20) * vwap) * (high - close)))
alpha026 = (-1 * ts_max(correlation(ts_rank(volume, 5), ts_rank(high, 5), 5), 3))
alpha027 = ((0.5 < rank((sum(correlation(rank(volume), rank(vwap), 6), 2) / 2.0))) ? (-1 * 1) : 1)
alpha028 = scale(((correlation(adv20, low, 5) + ((high + low) / 2)) - close))
alpha029 = (min(product(rank(rank(scale(log(sum(ts_min(rank(rank((-1 * rank(delta((close - 1), 5))))), 2), 1))))), 1), 5) + ts_rank(delay((-1 * returns), 6), 5))
alpha030 = (((1.0 - rank(((sign((close - delay(close, 1))) + sign((delay(close, 1) - delay(close, 2)))) + sign((delay(close, 2) - delay(close, 3)))))) * sum(volume, 5)) / sum(volume, 20))
```

### alpha031 – alpha040

```text
alpha031 = ((rank(rank(rank(decay_linear((-1 * rank(rank(delta(close, 10)))), 10)))) + rank((-1 * delta(close, 3)))) + sign(scale(correlation(adv20, low, 12))))
alpha032 = (scale(((sum(close, 7) / 7) - close)) + (20 * scale(correlation(vwap, delay(close, 5), 230))))
alpha033 = rank((-1 * ((1 - (open / close))^1)))
alpha034 = rank(((1 - rank((stddev(returns, 2) / stddev(returns, 5)))) + (1 - rank(delta(close, 1)))))
alpha035 = ((Ts_Rank(volume, 32) * (1 - Ts_Rank(((close + high) - low), 16))) * (1 - Ts_Rank(returns, 32)))
alpha036 = (((((2.21 * rank(correlation((close - open), delay(volume, 1), 15))) + (0.7 * rank((open - close)))) + (0.73 * rank(Ts_Rank(delay((-1 * returns), 6), 5)))) + rank(abs(correlation(vwap, adv20, 6)))) + (0.6 * rank((((sum(close, 200) / 200) - open) * (close - open)))))
alpha037 = (rank(correlation(delay((open - close), 1), close, 200)) + rank((open - close)))
alpha038 = ((-1 * rank(Ts_Rank(close, 10))) * rank((close / open)))
alpha039 = ((-1 * rank((delta(close, 7) * (1 - rank(decay_linear((volume / adv20), 9)))))) * (1 + rank(sum(returns, 250))))
alpha040 = ((-1 * rank(stddev(high, 10))) * correlation(high, volume, 10))
```

### alpha041 – alpha050

```text
alpha041 = (((high * low)^0.5) - vwap)
alpha042 = (rank((vwap - close)) / rank((vwap + close)))
alpha043 = (ts_rank((volume / adv20), 20) * ts_rank((-1 * delta(close, 7)), 8))
alpha044 = (-1 * correlation(high, rank(volume), 5))
alpha045 = (-1 * ((rank((sum(delay(close, 5), 20) / 20)) * correlation(close, volume, 2)) * rank(correlation(sum(close, 5), sum(close, 20), 2))))
alpha046 = ((0.25 < (((delay(close, 20) - delay(close, 10)) / 10) - ((delay(close, 10) - close) / 10))) ? (-1 * 1) : (((((delay(close, 20) - delay(close, 10)) / 10) - ((delay(close, 10) - close) / 10)) < 0) ? 1 : ((-1 * 1) * (close - delay(close, 1)))))
alpha047 = ((((rank((1 / close)) * volume) / adv20) * ((high * rank((high - close))) / (sum(high, 5) / 5))) - rank((vwap - delay(vwap, 5))))
alpha048 = (indneutralize(((correlation(delta(close, 1), delta(delay(close, 1), 1), 250) * delta(close, 1)) / close), IndClass.subindustry) / sum(((delta(close, 1) / delay(close, 1))^2), 250))
alpha049 = (((((delay(close, 20) - delay(close, 10)) / 10) - ((delay(close, 10) - close) / 10)) < (-1 * 0.1)) ? 1 : ((-1 * 1) * (close - delay(close, 1))))
alpha050 = (-1 * ts_max(rank(correlation(rank(volume), rank(vwap), 5)), 5))
```

### alpha051 – alpha060

```text
alpha051 = (((((delay(close, 20) - delay(close, 10)) / 10) - ((delay(close, 10) - close) / 10)) < (-1 * 0.05)) ? 1 : ((-1 * 1) * (close - delay(close, 1))))
alpha052 = ((((-1 * ts_min(low, 5)) + delay(ts_min(low, 5), 5)) * rank(((sum(returns, 240) - sum(returns, 20)) / 220))) * ts_rank(volume, 5))
alpha053 = (-1 * delta((((close - low) - (high - close)) / (close - low)), 9))
alpha054 = ((-1 * ((low - close) * (open^5))) / ((low - high) * (close^5)))
alpha055 = (-1 * correlation(rank(((close - ts_min(low, 12)) / (ts_max(high, 12) - ts_min(low, 12)))), rank(volume), 6))
alpha056 = (0 - (1 * (rank((sum(returns, 10) / sum(sum(returns, 2), 3))) * rank((returns * cap)))))
alpha057 = (0 - (1 * ((close - vwap) / decay_linear(rank(ts_argmax(close, 30)), 2))))
alpha058 = (-1 * Ts_Rank(decay_linear(correlation(IndNeutralize(vwap, IndClass.sector), volume, 3.92795), 7.89291), 5.50322))
alpha059 = (-1 * Ts_Rank(decay_linear(correlation(IndNeutralize(((vwap * 0.728317) + (vwap * (1 - 0.728317))), IndClass.industry), volume, 4.25197), 16.2289), 8.19648))
alpha060 = (0 - (1 * ((2 * scale(rank(((((close - low) - (high - close)) / (high - low)) * volume)))) - scale(rank(ts_argmax(close, 10))))))
```

### alpha061 – alpha070

```text
alpha061 = (rank((vwap - ts_min(vwap, 16.1219))) < rank(correlation(vwap, adv180, 17.9282)))
alpha062 = ((rank(correlation(vwap, sum(adv20, 22.4101), 9.91009)) < rank(((rank(open) + rank(open)) < (rank(((high + low) / 2)) + rank(high))))) * -1)
alpha063 = ((rank(decay_linear(delta(IndNeutralize(close, IndClass.industry), 2.25164), 8.22237)) - rank(decay_linear(correlation(((vwap * 0.318108) + (open * (1 - 0.318108))), sum(adv180, 37.2467), 13.557), 12.2883))) * -1)
alpha064 = ((rank(correlation(sum(((open * 0.178404) + (low * (1 - 0.178404))), 12.7054), sum(adv120, 12.7054), 16.6208)) < rank(delta(((((high + low) / 2) * 0.178404) + (vwap * (1 - 0.178404))), 3.69741))) * -1)
alpha065 = ((rank(correlation(((open * 0.00817205) + (vwap * (1 - 0.00817205))), sum(adv60, 8.6911), 6.40374)) < rank((open - ts_min(open, 13.635)))) * -1)
alpha066 = ((rank(decay_linear(delta(vwap, 3.51013), 7.23052)) + Ts_Rank(decay_linear(((((low * 0.96633) + (low * (1 - 0.96633))) - vwap) / (open - ((high + low) / 2))), 11.4157), 6.72611)) * -1)
alpha067 = ((rank((high - ts_min(high, 2.14593)))^rank(correlation(IndNeutralize(vwap, IndClass.sector), IndNeutralize(adv20, IndClass.subindustry), 6.02936))) * -1)
alpha068 = ((Ts_Rank(correlation(rank(high), rank(adv15), 8.91644), 13.9333) < rank(delta(((close * 0.518371) + (low * (1 - 0.518371))), 1.06157))) * -1)
alpha069 = ((rank(ts_max(delta(IndNeutralize(vwap, IndClass.industry), 2.72412), 4.79344))^Ts_Rank(correlation(((close * 0.490655) + (vwap * (1 - 0.490655))), adv20, 4.92416), 9.0615)) * -1)
alpha070 = ((rank(delta(vwap, 1.29456))^Ts_Rank(correlation(IndNeutralize(close, IndClass.industry), adv50, 17.8256), 17.9171)) * -1)
```

### alpha071 – alpha080

```text
alpha071 = max(Ts_Rank(decay_linear(correlation(Ts_Rank(close, 3.43976), Ts_Rank(adv180, 12.0647), 18.0175), 4.20501), 15.6948), Ts_Rank(decay_linear((rank(((low + open) - (vwap + vwap)))^2), 16.4662), 4.4388))
alpha072 = (rank(decay_linear(correlation(((high + low) / 2), adv40, 8.93345), 10.1519)) / rank(decay_linear(correlation(Ts_Rank(vwap, 3.72469), Ts_Rank(volume, 18.5188), 6.86671), 2.95011)))
alpha073 = (max(rank(decay_linear(delta(vwap, 4.72775), 2.91864)), Ts_Rank(decay_linear(((delta(((open * 0.147155) + (low * (1 - 0.147155))), 2.03608) / ((open * 0.147155) + (low * (1 - 0.147155)))) * -1), 3.33829), 16.7411)) * -1)
alpha074 = ((rank(correlation(close, sum(adv30, 37.4843), 15.1365)) < rank(correlation(rank(((high * 0.0261661) + (vwap * (1 - 0.0261661)))), rank(volume), 11.4791))) * -1)
alpha075 = (rank(correlation(vwap, volume, 4.24304)) < rank(correlation(rank(low), rank(adv50), 12.4413)))
alpha076 = (max(rank(decay_linear(delta(vwap, 1.24383), 11.8259)), Ts_Rank(decay_linear(Ts_Rank(correlation(IndNeutralize(low, IndClass.sector), adv81, 8.14941), 19.569), 17.1543), 19.383)) * -1)
alpha077 = min(rank(decay_linear(((((high + low) / 2) + high) - (vwap + high)), 20.0451)), rank(decay_linear(correlation(((high + low) / 2), adv40, 3.1614), 5.64125)))
alpha078 = (rank(correlation(sum(((low * 0.352233) + (vwap * (1 - 0.352233))), 19.7428), sum(adv40, 19.7428), 6.83313))^rank(correlation(rank(vwap), rank(volume), 5.77492)))
alpha079 = (rank(delta(IndNeutralize(((close * 0.60733) + (open * (1 - 0.60733))), IndClass.sector), 1.23438)) < rank(correlation(Ts_Rank(vwap, 3.60973), Ts_Rank(adv150, 9.18637), 14.6644)))
alpha080 = ((rank(Sign(delta(IndNeutralize(((open * 0.868128) + (high * (1 - 0.868128))), IndClass.industry), 4.04545)))^Ts_Rank(correlation(high, adv10, 5.11456), 5.53756)) * -1)
```

### alpha081 – alpha090

```text
alpha081 = ((rank(Log(product(rank((rank(correlation(vwap, sum(adv10, 49.6054), 8.47743))^4)), 14.9655))) < rank(correlation(rank(vwap), rank(volume), 5.07914))) * -1)
alpha082 = (min(rank(decay_linear(delta(open, 1.46063), 14.8717)), Ts_Rank(decay_linear(correlation(IndNeutralize(volume, IndClass.sector), ((open * 0.634196) + (open * (1 - 0.634196))), 17.4842), 6.92131), 13.4283)) * -1)
alpha083 = ((rank(delay(((high - low) / (sum(close, 5) / 5)), 2)) * rank(rank(volume))) / (((high - low) / (sum(close, 5) / 5)) / (vwap - close)))
alpha084 = SignedPower(Ts_Rank((vwap - ts_max(vwap, 15.3217)), 20.7127), delta(close, 4.96796))
alpha085 = (rank(correlation(((high * 0.876703) + (close * (1 - 0.876703))), adv30, 9.61331))^rank(correlation(Ts_Rank(((high + low) / 2), 3.70596), Ts_Rank(volume, 10.1595), 7.11408)))
alpha086 = ((Ts_Rank(correlation(close, sum(adv20, 14.7444), 6.00049), 20.4195) < rank(((open + close) - (vwap + open)))) * -1)
alpha087 = (max(rank(decay_linear(delta(((close * 0.369701) + (vwap * (1 - 0.369701))), 1.91233), 2.65461)), Ts_Rank(decay_linear(abs(correlation(IndNeutralize(adv81, IndClass.industry), close, 13.4132)), 4.89768), 14.4535)) * -1)
alpha088 = min(rank(decay_linear(((rank(open) + rank(low)) - (rank(high) + rank(close))), 8.06882)), Ts_Rank(decay_linear(correlation(Ts_Rank(close, 8.44728), Ts_Rank(adv60, 20.6966), 8.01266), 6.65053), 2.61957))
alpha089 = (Ts_Rank(decay_linear(correlation(((low * 0.967285) + (low * (1 - 0.967285))), adv10, 6.94279), 5.51607), 3.79744) - Ts_Rank(decay_linear(delta(IndNeutralize(vwap, IndClass.industry), 3.48158), 10.1466), 15.3012))
alpha090 = ((rank((close - ts_max(close, 4.66719)))^Ts_Rank(correlation(IndNeutralize(adv40, IndClass.subindustry), low, 5.38375), 3.21856)) * -1)
```

### alpha091 – alpha100

```text
alpha091 = ((Ts_Rank(decay_linear(decay_linear(correlation(IndNeutralize(close, IndClass.industry), volume, 9.74928), 16.398), 3.83219), 4.8667) - rank(decay_linear(correlation(vwap, adv30, 4.01303), 2.6809))) * -1)
alpha092 = min(Ts_Rank(decay_linear(((((high + low) / 2) + close) < (low + open)), 14.7221), 18.8683), Ts_Rank(decay_linear(correlation(rank(low), rank(adv30), 7.58555), 6.94024), 6.80584))
alpha093 = (Ts_Rank(decay_linear(correlation(IndNeutralize(vwap, IndClass.industry), adv81, 17.4193), 19.848), 7.54455) / rank(decay_linear(delta(((close * 0.524434) + (vwap * (1 - 0.524434))), 2.77377), 16.2664)))
alpha094 = ((rank((vwap - ts_min(vwap, 11.5783)))^Ts_Rank(correlation(Ts_Rank(vwap, 19.6462), Ts_Rank(adv60, 4.02992), 18.0926), 2.70756)) * -1)
alpha095 = (rank((open - ts_min(open, 12.4105))) < Ts_Rank((rank(correlation(sum(((high + low) / 2), 19.1351), sum(adv40, 19.1351), 12.8742))^5), 11.7584))
alpha096 = (max(Ts_Rank(decay_linear(correlation(rank(vwap), rank(volume), 3.83878), 4.16783), 8.38151), Ts_Rank(decay_linear(Ts_ArgMax(correlation(Ts_Rank(close, 7.45404), Ts_Rank(adv60, 4.13242), 3.65459), 12.6556), 14.0365), 13.4143)) * -1)
alpha097 = ((rank(decay_linear(delta(IndNeutralize(((low * 0.721001) + (vwap * (1 - 0.721001))), IndClass.industry), 3.3705), 20.4523)) - Ts_Rank(decay_linear(Ts_Rank(correlation(Ts_Rank(low, 7.87871), Ts_Rank(adv60, 17.255), 4.97547), 18.5925), 15.7152), 6.71659)) * -1)
alpha098 = (rank(decay_linear(correlation(vwap, sum(adv5, 26.4719), 4.58418), 7.18088)) - rank(decay_linear(Ts_Rank(Ts_ArgMin(correlation(rank(open), rank(adv15), 20.8187), 8.62571), 6.95668), 8.07206)))
alpha099 = ((rank(correlation(sum(((high + low) / 2), 19.8975), sum(adv60, 19.8975), 8.8136)) < rank(correlation(low, volume, 6.28259))) * -1)
alpha100 = (0 - (1 * (((1.5 * scale(indneutralize(indneutralize(rank(((((close - low) - (high - close)) / (high - low)) * volume)), IndClass.subindustry), IndClass.subindustry))) - scale(indneutralize((correlation(close, rank(adv20), 5) - rank(ts_argmin(close, 30))), IndClass.subindustry))) * (volume / adv20))))
```

### alpha101

```text
alpha101 = ((close - open) / ((high - low) + .001))
```
