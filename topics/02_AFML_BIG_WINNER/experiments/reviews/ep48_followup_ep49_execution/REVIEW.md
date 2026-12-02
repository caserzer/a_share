# EP48 后续实验与 EP49 执行结果的复评

2026-12-02，北京时间。评审对象为所附意见第 275–336 行。**建议部分采纳。500 万元 C5 是有历史证据支持的下一轮候选。200 万元应保留 C2 参照。2,000 万元连续双腿账适合提出独立影子观察方案。** 现有证据支持以上三个不同层次的判断。EP49 预指定的两个完整账户均未通过，EP48 父版 B 未获提名。[EP49 机器裁决](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/verdicts.json) · [EP48 父版裁决](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/decision.json) · [EP48 后续登记的前瞻边界](../../pending/48_ridge_alpha101_liquidity_fusion/FOLLOWUP_REGISTRATION.md)

## 500 万元究竟达到了哪一条标准

附件第 305–310、327、336 行混用了两个比较对象。**+32.62 bp/月**来自 500 万元 `C5_raw` 减 **500 万元原账**。为核对机构账保真度，另用封存的 49 + 18 个完整月，逐段逐月配对 **2,000 万元原账**。下表为相位 0、基准费表；均值、95% 区间及删月均值的单位均为 bp/月。

| 账户 | 同本金原账月差 [95% 区间] | 2,000 万原账月差 [95% 区间] | 对 2,000 万逐段删最佳三月 | 两段 β | 全期主动 IR |
|---|---:|---:|---:|---:|---:|
| 500 万 C5_raw | +32.62 [+10.05, +49.44] | **+23.71 [+3.85, +37.78]** | +7.59 | 0.829 / 0.774 | 1.561 |
| 500 万 C5_sub | +27.95 [+3.47, +44.76] | **+19.04 [−0.88, +31.77]** | +2.70 | 0.837 / 0.782 | 1.500 |
| 200 万 C2_sub | +30.94 [−26.32, +91.00] | **+1.46 [−41.80, +46.12]** | −31.91 | 0.824 / 0.809 | 1.149 |

第五道门要求机构账月差均值 ≥−10、区间下界 >−30、两段 β 偏差各 ≤0.10。**500 万两个消融账户在主相位均满足该门的三个数值条件**，包括区间跨零的 `C5_sub`。200 万 `C2_sub` 的区间下界低于门槛。500 万 `C5_raw` 的两段成交率 94.03% / 93.53%、现金占比 6.33% / 7.65%、最低佣金触发率 10.14% / 8.28% 也属实。其对机构账的单月差从 2025 年 7 月的 −194.91 bp 到 2026 年 8 月的 +292.18 bp，月均保真门槛容许逐月路径存在分歧。[月收益](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/months.csv) · [账户统计](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/accounts.csv) · [登记的五道门](../../pending/49_small_capital_sleeve_concentration/README.md) · [直接配对复算](recheck.py)

**完整工程验收仍缺两类证据。** `raw/sub` 都只有相位 0 的分段账；C5 的第二个相位及 1,391 日连续账属于 `full`，不能跨账户借用。其次，`raw/sub` 的选股信号来自前收，执行器随后读实际开盘价、当日买卖方向许可和可售库存，在同一开盘计入可卖资金、计算股数并净额成交。这个基准适合识别整手损耗，实际账户能否发出并成交同一批订单仍待验证。EP48 所谓“卡在 1,000 万元”也限于原 B/M2 在四个测试本金中、两段成交率均达 90% 的最低一档。[执行矩阵](../../pending/49_small_capital_sleeve_concentration/execution_r1/code/run49.py) · [开盘资金和买量计算](../../pending/49_small_capital_sleeve_concentration/execution_r1/code/portfolio49.py) · [EP48 容量表](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/capacity.csv)

## 封单确实压低成交率，账本不支持“利用率上限 50%”

附件第 312–314 行正确识别了两项约束。前收冻结时，同一场预计卖款不计入可预留现金；若开盘价高于冻结买价或低于冻结卖价，相关外单无法成交。对各自主规格，200 万从 `sub` 到 `sealed` 的两段成交率从 94.64% / 95.13% 降至 42.94% / 43.45%，500 万从 94.69% / 94.66% 降至 42.53% / 42.97%。两臂同时改变了数量冻结时点、限价和资金预留。拒单发生在哪一步可以实数，三者对收益的独立贡献还需控制其余条件。[账户统计](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/accounts.csv) · [冻结与撮合契约](../../pending/49_small_capital_sleeve_concentration/code/registration_contract.py)

500 万元第一段各有 1,482 个已到过一次持有期的轮换袖日。以该袖前一收盘的股票市值除以含现金和应收的袖权益，以实际获配股数判断当天有无买卖。

| 口径 | 轮换前夜股票占比中位数 | 股票占比 ≥95% 的袖日 | 同袖同日既买又卖 | 整户单日最高股票占比 |
|---|---:|---:|---:|---:|
| C5_sub | 95.01% | 743 / 1,482 | 1,479 / 1,482 | 99.30% |
| C5_sealed | **47.43%** | **13 / 1,482** | **949 / 1,482** | **75.78%** |
| C5_full | 47.98% | 28 / 1,482 | 1,017 / 1,482 | 76.78% |

95% 准确描述了封单**之前**的典型仓位。封单后，既有持仓可以续持，袖中已有现金也能买入；轮换日卖款须等待该袖后续合法买点。账本支持现金等待造成拖累，同时给出了“每次只能卖出、固定隔轮空仓、整户至多半仓”的直接反例。附件所引 1.786 亿预留削买、3.322 亿限价拒单取自 **C5_full** 第一段；同段 **C5_sealed** 为 1.790 亿、3.347 亿。两项分别按前收限价和开盘价计量，属于反复轮换中的累计订单金额，不能相加当作亏损。限价确实按跳空方向筛选成交；要称为“严重逆向选择”，还须比较不同成交组自可执行时点起的后续有方向收益及滑点。[分袖日账](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/arms/C5_sealed/5000000/base/0/1/sleeves.parquet) · [实际分配](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/arms/C5_sealed/5000000/base/0/1/allocations.parquet) · [逐原因金额](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/execution_constraints.csv)

## 200 万元规格与高价替补的取舍

**“C5_sub 显著优于 C2_sub”不成立。** 附件第 317 行的全期日主动 IR 为 1.338 对 1.149；在 67 个完整月的 1,352 个共同日收益上，按月块成对重抽，**IR 差 +0.187，95% 区间 [−0.418, +0.662]**。月均费后差为 **+7.76 bp [−40.50, +48.91]**，逐段删最佳三月后为 −23.77。C5 的年化跟踪误差确实较低，差 −0.84 个百分点，区间 [−1.45, −0.31]；但 `C5_sub` 两段成交率仅 87.74% / 87.87%，现金 12.08% / 13.41%，第一段低佣触发率 36.07% 也超过 200 万档上限。其两段 β 为 0.750 / 0.635，对机构账绝对偏差分别约 0.103 / 0.154，均超过 0.10。C2 与 C5 同时改了 Ridge 袖数、H5 袖数、席位数和轮换排期。五相位 IR 0.215–0.697 只实测于 `C2_full`。据此保留两种排期对照更有依据。[风险表](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/risk.csv) · [原始相位与逐账指标](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/accounts.csv) · [配对 IR 算法](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/code/evaluate48.py)

**200 万高价席位轮空明显改善，主要降幅已在浓缩步骤出现。** 第一段按开盘价至少 100 元、原袖未持有且被选中的席位计，父账零获配 4,490 / 4,875（92.1%），`C2_raw` 为 87 / 616（14.1%），`C2_sub` 为 27 / 561（4.8%）。直接从 4,490 比到 27 同时改变了轮换次数、席位数和候选集合。替补相对 raw 的全期月差为 +3.19 bp [−2.03, +8.94]。[新席位分母与轮空数](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/high_price_seats.csv) · [分步月差](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/paired_statistics.csv)

**500 万替补的 −4.67 bp/月成立，“误伤科技龙头”不足以解释金额。** `C5_sub` 两段共记录 255 次不可负担跳过，涉及五只股票，其中贵州茅台 155 次、寒武纪 63 次、中际旭创 3 次。对 `sub − raw` 按证券重建每月净值变动，以各账月初净值归一后再作差。五只曾跳过证券自身合计 **−0.64 bp/月**，其中中际旭创 −0.69、寒武纪 +0.01。其余证券合计 **−4.03 bp/月**。这是两条真实模拟路径的损益归属，反映递补去向、其他持仓和现金反馈；跳过次数本身不等于放弃了一手可成交的盈利仓位。[跳过明细第一段](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/arms/C5_sub/5000000/base/0/1/skipped.parquet) · [第二段](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/arms/C5_sub/5000000/base/0/2/skipped.parquet) · [逐日逐月核平的复算](recheck.py)

**回填宜列作低优先级。** 两档主规格的 `full − sealed` 全期分别为 +1.30、−1.83 bp/月，区间均跨零。最低佣金触发率增加约 6–7 个百分点，成交率只增加 0.13–0.24 个百分点。这个结论适用于本次前收封单与现金预留规则。200 万第二段单独仍录得 +4.50 bp/月 [+1.49, +8.28]。[配对结果](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/paired_statistics.csv) · [同状态回填归因](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/same_state_topup.csv)

## EP48 的归因、再平衡与市场状态

| 附件判断 | 复核结果与适用范围 |
|---|---|
| 1,066 个覆盖日上的主要贡献来自行业和选股 | **采纳覆盖日结论。** 行业配置和选股残差分别年化 +6.78%、+6.36%，各贡献 0.805、0.756 个 IR 单位。后者两段区间均高于零，但其定义是扣除登记的市场、行业与五项风格后的剩余项。金融簇两段平均主动权重均为正（+2.63%、+2.17%），变号的是年化配置贡献（+1.08%、−1.36%）。银行单行业也两段超配，贡献为 +0.26%、−1.41%。20 个账户分段核平能排查账内错漏，仍须区分行情、权重及真实成交的外部有效性。[分项区间](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_1/components.csv) · [行业与金融簇](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_1/sector_summary.csv) · [核账验证](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/verification.json) |
| 322 个未覆盖日使全期机制存在选择偏差 | **采纳不能外推。** 全期账户 IR 1.505 与覆盖日 IR 1.981 衡量不同样本。单一原因中，140 天缺定期调样生效权重，134 天权重或成员不匹配，41 天缺漂移收益，另有 7 天为总回报或复合缺项。独立 A 账 −16.59%、H5 门控账 +25.51% 是缺口日主动收益的算术和。按联合账实际前收权重逐日重算，Ridge 贡献 **−9.39 个百分点**，H5 **+7.42**，合计 **−1.96**；用联合账两腿收益机械按固定 70:30 加权则为 **−4.56**。两腿确有抵消，权重漂移也有影响。被动调样冲击仍是待检验假说；补数须记录生效日、历史已知时间和缺失总回报。[遗漏日期与原因](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_1/unexplained/) · [联合账逐日双腿](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_2/daily_legs.parquet) |
| 双腿有分散价值，再平衡是稳定收益来源 | **分散证据成立，再平衡证据较弱。** 两段腿主动收益相关为 +0.066 / −0.050。同开盘条件省费 10.78 万元，第二段联合账相对两本独立资金账仍少 6.33 万元。Q2 的 −0.221 / −0.436 是 135 / 56 个样本日的点估计，原表没有相关系数置信区间。第二段组合在该象限年化主动收益仍为 −6.41%。2025-02-28 自然漂移账的 Ridge 权重为 76.11%。从同一断点状态仅调一次，随后 390 个共同收益日累计净收益差 +3.18 个百分点、IR 差 +0.213，说明这个断点的权重确有影响。带宽调权对自然漂移第二段为 +13.64 bp/月 [+0.90, +27.75]；**68 月主比较仅 +3.10 [−1.41, +7.85]**，第一段为 −0.73。年度调权 IR 1.533 是点估计，且实际发生划拨的交易日为年度账 7 天、带宽账 5 天。调拨前后 NAV 核平验证了无资金跳变，市场冲击仍未实测。[清算与双腿](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_2/summary.csv) · [象限](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/R1_1/quadrants.csv) · [带宽全期与分段区间](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/paired_statistics.csv) · [连续账调拨](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/R1_2/) |
| 门控、动态近邻和即时响应尚不足以支持改模 | **采纳冻结主模型的建议。** 单腿流动性门控 +16.79、带宽账门控 +1.06、动态近邻对季初静态 +18.22 bp/月，区间均跨零。这三项对照中，动态近邻第二段的最佳三个月为 2025 年 7–9 月；单腿门控的第二段为 5、6、7 月，连续带宽门控全期前三为 2024-01、2022-03、2022-07。120 日域较原 60 日域为 −16.25 [−38.21, −0.71]，OOD 收缩为 −0.29 [−2.46, +1.44]，仅 35 个 OOD 信号日。40.2% 指相邻因子集合的 Jaccard 换手。主轴 Q1→Q2 第 1–5 日，原轮换减即时重选为 +3.49 / +3.75 bp/日，分别只有 5 / 2 个独立事件簇，两段区间跨零。足以保留原排期，尚不能选出全局最优反应速度。[删月名单](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/paired_statistics.csv) · [影子事件](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/R1_1/events.csv) · [近邻几何与覆盖](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/REPORT.md) |
| H5 右尾集中，Ridge 在第二段上涨象限吃亏 | **采纳。** H5 门控单账事后前十股占普通收益日证券净损益的 97.41%，占全部正利润 40.97%。在 67 个完整月，把这十只的前收持仓收益替换为同池等权收益并保留实际交易和费用，IR 从 1.181 降至 0.437。−4.68% 是 1,066 个可归因日的年化费用贡献。第二段 Ridge 的 Q1/Q2 β 为 0.495 / 0.457，年化主动收益为 −19.38% / −15.87%。`M2_liq` 第二段删最佳三月 IR 为 −0.450，两段分别删三月后合并仍为 +0.882。[集中度](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_3/concentration.csv) · [持仓反事实](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_3/counterfactual.csv) · [时间压力测试](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/results/P1_3/time_stress.csv) |

## 后续建议的取舍

- **2,000 万元影子观察可以单独提案。** 盘前固定起始日期、初始持仓与现金、调权规则和比较账户。若目的是识别近邻增益，动态与季初静态两账应使用相同的连续资金调拨规则；若目的是识别调权增益，应保留同一选股规则的自然漂移对照。EP48 对 B 的原裁决仍为未获提名。[前瞻隔离约定](../../pending/48_ridge_alpha101_liquidity_fusion/FOLLOWUP_REGISTRATION.md) · [父版裁决](../../pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/decision.json)
- **方案 A 可作为新的早盘执行假说。** 先按前收名单发出卖单，待收到实际成交回报并确认账户可用余额后，再于连续竞价按当时买量、报价和费用下单，记录部分成交与未成交。日线 open 可能来自 9:25 集合竞价；集合竞价未产生开盘价时，也可能来自之后的首笔连续竞价。均不能直接充当买单到达后可得的价格和数量。当前 EP49 登记输入只支持日线开盘代理。历史验证需要能区分集合成交、买单到达后的盘口/成交与量的盘中数据，真实可得量仍须用券商回报检验。更改买卖时点也会改变跨袖轧差机会，须重新计费。保护价应按当日、板块、申报阶段的规则及订单到达时基准价校验；昨收乘 0.97 是策略报价，不能当作统一跌停价。[本次输入](../../pending/49_small_capital_sleeve_concentration/execution_r1/results/execution_inputs.csv) · [上交所交易规则](https://www.sse.com.cn/lawandrules/sselawsrules2025/stocks/exchange/c/c_20260424_10816482.shtml) · [深交所交易规则](https://www.szse.cn/lawrules/rule/trade/current/t20260424_620190.html)
- **方案 B 的卖款折扣不能保证自筹。** 普通现金账户在卖出成交、资金可用后可以当日再买。若可用现金为零，预计卖出 10 万元，先为同场买单计入 9 万元；一旦卖单零成交而买单成交，就会出现资金缺口，或买单在报入前被券商拒绝。作为纯情景测算可以标明假设；作为自筹候选必须能证明每笔买单报入时已有足额可用资金。若修订实验要区分资金与限价的作用，可在同一可执行买入时点，分别只改限价规则或只改是否使用已确认卖款。[深交所交易规则第 3.1.1 条](https://docs.static.szse.cn/www/lawrules/rule/trade/W020260424690713155663.pdf#page=7) · [券商关于成交后资金可用的说明](https://edu.eastmoneysec.com/CaiFuShuYuan/JiChuZhiShi)
- **500 万优先复核 C5，200 万同时保留 C2。** 均须给新执行规则单独登记，复核全相位、跨断点连续账及同规模与机构账的月差。附件建议的 Ridge 4 袖无法整除固定 10 日持有期，沿用当前契约可选 5 袖。200 万按 70:30 配置，Ridge 5 袖 × 10–12 席初始每席 2.33–2.80 万元，H5 5 袖 × 4–5 席为 2.40–3.00 万元。整袖买得起一手和单票满足 `2/K` 风险上限是不同条件。“免五普遍可得”缺乏依据，沪深普通 A 股公开佣金口径有每笔 5 元最低额。万三与已登记的万一点二均应按对应账户的实际费表计费。[排期与单票约束](../../pending/49_small_capital_sleeve_concentration/code/registration_contract.py) · [已登记敏感性](../../pending/49_small_capital_sleeve_concentration/config.yaml) · [上交所股票投资费用说明](https://one.sse.com.cn/onething/gptz/) · [佣金收费通知](https://www.chinatax.gov.cn/chinatax/n810341/n810765/n812203/200202/c1209808/content.html)

本次复评核验了 EP48 follow-up 的 456 项和 EP49 的 1,217 项交付指纹。新增数字均从封存账本事后计算。月差沿用段内三月块、10,000 次重抽、种子 4601；IR 差在相同完整月上成对重抽日收益的一、二阶矩。逐券损益用相邻估值差、外部净成交、实付费用和现金红利权益重建，逐日对上账户净值，逐月对上原表费后收益。复核脚本只读账本，使用项目 Python 环境运行 `python recheck.py` 即可复算。[复核脚本](recheck.py) · [EP48 交付清单](../../pending/48_ridge_alpha101_liquidity_fusion/followup_r1/delivery.sha256) · [EP49 交付清单](../../pending/49_small_capital_sleeve_concentration/execution_r1/delivery.sha256)

