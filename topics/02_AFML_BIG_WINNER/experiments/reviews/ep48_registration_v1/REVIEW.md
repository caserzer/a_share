# EP48 第 1 版执行前评审

**评审结论：建议修订后执行。** 2,000 万元单账 B 与同券商双子账 M2 的比较值得保留。两段历史、唯一主臂、共同信号池和统计方法已冻结。当前 F0 有一条与实际券商撮合相矛盾的验收条件，C1 的历史分母引用有误，B_exit5 的半程成交时钟也需要补齐。前两项会影响主对照验收或规模解释，第三项会影响机制对照。评审复算了已封存的数据和订单样例，未回放 EP48 新策略。[登记原文](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [机器配置](../../pending/48_ridge_alpha101_liquidity_fusion/config.yaml)

## 复核得到的研究依据

- 当前 27 个登记文件的实体 SHA-256 全部匹配，5 个登记测试通过。EP47 的 A 分数与原 Ridge 在 H5 共同池内都得到 407,372 个相同股票日，分数最大绝对差约 3.67×10⁻¹³。该结果支持冻结输入和共同池设计；这五个测试的覆盖范围是登记合同与选择器样例。[登记指纹](../../pending/48_ridge_alpha101_liquidity_fusion/registration.sha256) · [边界测试](../../pending/48_ridge_alpha101_liquidity_fusion/tests/test_registration.py) · [A 分数核对](../../pending/47_ridge_liquidity_csi300/execution_r2/code/models47.py)
- 高非流动性 H5 Top10 在第 6–10 日相对当日合资格池等权收益，两段分别为 **−34.77、−36.59 bp**，分别有 883、298 个信号日可观察。低非流动性组在两段为 **+5.46、+59.88 bp**。高组的负方向在两个阶段都出现，低组优势幅度更依赖第二段。这是按组内有观测日期计算的描述性证据，两个阶段都曾参与假说发现。[EP47 逐日分层](../../pending/47_ridge_liquidity_csi300/execution_r2/results/h1_date_cells.parquet) · [统计代码](../../pending/47_ridge_liquidity_csi300/execution_r2/code/h1.py)

## 执行前需要解决的问题

### 1. 高优先级 · F0 的 M2 退化条件无法普遍成立

登记要求“无跨腿反向单时，两独立账之和等于同券商 M2”。同时，L1 要求同股同向需求也先合并，再取整、收佣。用登记引用的 `split_order` 直接复算，取主板、股价 10 元、资金充足、允许双向成交：

| 两腿同日对同股的需求 | 各自独立下单 | M2 合单 |
|---|---|---|
| 各买 60 股 | 合计成交 0 股 | 成交 100 股 |
| 各买 100 股 | 成交 200 股，佣金共 10 元 | 成交 200 股，佣金 5 元 |

两例均无反向单。即使仓位完全相同，现金也可能因最低佣金而不同。**修订建议**：在初始状态一致、整个测试路径中两腿无同股同日外部委托、无跨腿资金补贴且公司行动分摊相同的受控样例上验证退化等式。另用同向并单、反向抵消、部分成交和最低佣金样例验证 M2。人民币主对照应再给出一张同日同单桥，说明从 EP46 的 mix 到 EP47 公司行动和券商内核差在何处。当前 EP47 的 replay 固定建十袖，现成实码测试仅复现纯 A，不能替代十五袖 M2 的验收。[F0 与 L1 账户合同](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [券商取整和分费](../../pending/47_ridge_liquidity_csi300/execution_r2/code/broker47.py)

### 2. 高优先级 · C1 把 EP46 已发表成交率归给了另一种分母

EP48 将 `filled/(planned_all−blocked)` 称为 EP46 口径。EP46 汇总实际使用 `Σfilled/Σplanned_external`。其代码先记录按证券汇总的计划差额，之后才判断停牌或方向受阻。以 500 万元 mix 为例，原表为 **86.32%、86.55%**；直接从该计划额扣掉原表的 blocked 再除，得到 **86.42%、86.68%**。两组数字均低于 90%，但它们对应不同口径。尤其要注意，逐袖受阻金额与券商净委托金额可能采用不同汇总顺序，直接相减只能作为这个算术反例。[C1 定义](../../pending/48_ridge_alpha101_liquidity_fusion/config.yaml) · [EP46 订单构造](../../pending/46_forward_ridge_alpha101_h10/followup_v2/code/yuan_books.py) · [原成交率公式](../../pending/46_forward_ridge_alpha101_h10/followup_v2/code/summary_tables.py) · [已发表金额](../../pending/46_forward_ridge_alpha101_h10/followup_v2/results/E2a/metrics.csv)

**修订建议**：保留两种成交率。在同股、同日、同方向的券商净订单层冻结计划额、可交易计划额、现金缩减额、整手舍弃额和实成额，然后从这张表汇总。原 EP46 的复现单列。若要宣称解决了 500 万元碎股瓶颈，给 C1 独立判定，例如 B 在 500 万元两段都达到预定成交率，并报告与同档 M2 的差。当前 L1 的提名只考核 2,000 万元，单独通过 L1 无法回答 500 万元问题。[规模实验与提名门槛](../../pending/48_ridge_alpha101_liquidity_fusion/README.md)

### 3. 高优先级，限于机制臂 · B_exit5 在同一开盘使用成交结果再选股

B_exit5 以当开“实际可卖出的只数”决定回补数量，又顺位选择“当日可买”的 Ridge 股，在同一开盘成交。上游券商用实际开盘价相对涨跌停价判定方向是否可成交。如果先看到卖单结果、跳过当开受阻候选，再给递补股同一开盘价，就赋予半程接力账其他账户没有的执行能力。会同时污染 B_exit5−B_unfilt 和 B−B_exit5。[半程接力规则](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [开盘方向标记](../../pending/47_ridge_liquidity_csi300/execution_r2/code/broker47.py)

**修订建议**：锁定接力信号为半程开盘前一个交易日收盘，事前冻结候选、顺序、委托量和可用现金。依赖卖款确认的新增委托从下一合法可执行时点开始；当开受阻留现。明确续持、部分卖出、连续受阻到主轮换日时各批库存怎样处理。正文只给“新成交持仓”设置五日到期，当前测试函数却给整个 choice 重设到期日，没有区分新增股数与旧库存。[到期样例](../../pending/48_ridge_alpha101_liquidity_fusion/tests/test_registration.py)

### 4. 中优先级 · Top10 的实仓损益引用混入了其他排名

按已封存的 EP47 归因表，筛选 H5_T10、Amihud 分层，对原表的 net_pnl 求和，单位为段初单位本金的累计贡献：

| 筛选范围 | 低非流动性 | 高非流动性 |
|---|---:|---:|
| 全排名、全部持有窗口 | +45.29% | −14.18% |
| 入组排名 1–10、全部持有窗口 | +34.53% | −10.74% |
| 入组排名 1–10、仅 first5 | +34.93% | −10.53% |

登记引用的约 +45.30% 和 −14.17% 对应全排名合计，包含第 11–30 名和其他排名。文中 −35.23 bp 则确实属于 Top10 高组后五日的相对池等权收益。两类数字的单位、权重和持有窗口不同。请修正立项依据和 S1 说明，在实仓归因中同时列本金、资金占用与费用。前五日的 +9.11 bp 是相对池的收益，直接与绝对往返费率比较也不能得出同额净亏。[登记依据](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [实仓归因原表](../../pending/47_ridge_liquidity_csi300/execution_r2/results/h1_actual_attribution.csv) · [收益窗口原表](../../pending/47_ridge_liquidity_csi300/execution_r2/results/h1_summary.csv)

### 5. 中优先级 · B 的规则允许高非流动性头部股从 Ridge 通道重新入选

过滤只作用于 Alpha 配额。用冻结共同池按登记破同分与分位公式复算，1,389 个信号截面里共有 **3,759** 个高非流动性 H5 Top10 股票日，其中 **469** 个同时在 Ridge 前 K，另 **158** 个在 Ridge 的 (K, L_R] 缓冲带。后者能否留下取决于该袖旧仓；这些计数也没有应用期末停开规则，不能直接当作实仓笔数。它们说明“拒绝 Alpha 席位”和“最终避开该股票”是两个需要分别计数的结果。[席位规则](../../pending/48_ridge_alpha101_liquidity_fusion/README.md) · [冻结 Ridge 分数](../../pending/47_ridge_liquidity_csi300/execution_r2/results/scores_300.parquet) · [冻结非流动性](../../pending/47_ridge_liquidity_csi300/execution_r2/results/f0_300_daily.parquet)

**修订建议**：保留原选股规则，报告被拒后由 Ridge 重新入选、实际净减持、根本无外部交易三者的金额。M1 用同一袖、相同调仓前库存与现金切换门控，识别当次直接替换；B 与 B_unfilt 各自连续跑出的差用于报告包含后续库存反馈的总效果。另分列 high、missing、截面不足三种排除原因，明确 M1 使用 K 而 B_exit5 使用 L_R 时，对夹在两界之间的股票如何标注。[席位归因与退出边界](../../pending/48_ridge_alpha101_liquidity_fusion/README.md)

## 结果的判读边界

- 保留 2,000 万元 B−M2、共同完整月、段内三月块、种子 4601 及既定门槛。把每月 −5 bp 写成可接受的非劣界值，注明其业务含义；“非劣”与“等价”分开使用。若非流动性门控净差只有正点估计，报告区间及删强月结果，机制结论保留不确定性。[判读规则](../../pending/48_ridge_alpha101_liquidity_fusion/config.yaml)
- “Ridge 相对宽基落后源于低 β”宜改为待检验解释。正 RankIC、较低组合 β 和较差主动收益可以同时出现；三者本身没有量化 β、风格与交易费用分别解释多少。2021–2026 两段都参与过前期研究，即使所有提名条件通过，也只产生历史候选。登记已正确保留另行盘前签收的前瞻边界。[EP46 风险拆解](../../pending/46_forward_ridge_alpha101_h10/followup_v2/results/R2/risk.csv) · [EP48 历史与前瞻边界](../../pending/48_ridge_alpha101_liquidity_fusion/README.md)
