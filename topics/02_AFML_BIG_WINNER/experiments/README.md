# Experiment Workspace

Experiment names are not fixed at project start. Copy
`templates/experiment_template/` into `pending/<short_slug>/` only after a
workstream has a concrete requirement, frozen label contract, and validation
gate.

Each experiment folder owns:

- `config.yaml`: all thresholds, paths, label contracts, gates, and data cutoff.
- `code/`: experiment-specific scripts only.
- `outputs/`: generated data, metrics, tables, figures, reports, manifests,
  publishable artifacts, local cache, and large raw artifacts.
- `tests/`: focused checks for the experiment contract.
- `notes/`: design notes, review notes, and decision logs.

Reusable code belongs in top-level `src/afml_big_winner/`, not inside an
experiment folder.

跨阶段研究报告：[EP40–EP45 选股实验复盘、经验与后续研究优先级](reviews/ep40_ep45/REPORT.md) · [完整报告与附录 PDF](reviews/ep40_ep45/EP40-EP45_研究复盘.pdf) · [EP48 执行结果评审与后续方向评估](reviews/ep48_post_execution/REVIEW.md) · [EP48 后续与 EP49 复评](reviews/ep48_followup_ep49_execution/REVIEW.md) · [EP50 与 EP50 后续实验完整评审](reviews/ep50_and_followup_execution/REVIEW.md)。

Current pending experiments:

- **EP55 静态延伸已执行。** EP53 七种原静态配置的 14 本账重放至 2026-12-04。R10_MIX 在 39 日下跌 5.13% / 5.71%，自 2021 年期初起的连续全期回撤升至 19.66% / 20.43%。九种十袖动态账在 17/18 个同相位比较中区间收益领先 R10_MIX。[登记](pending/55_static_extension/README.md) · [执行报告及逐日图](pending/55_static_extension/execution_r1/REPORT.md) · [跨阶段复盘](reviews/ep52_ep55_business_review/REVIEW.md)

- EP54 已执行。原窗口 5 项诊断、34 本新账和 102 组同相位配对已核平。只把 H5 改为分袖退款，原期收益少 15.12、16.69 个百分点，39 日历史延伸的差额缩至约 0.00、−0.05 个百分点。20 种规则及直接对照的两个相位延伸至 2026-12-04，24 条前瞻流首个合格日为 12-07。[执行报告](pending/54_dynamic_reserve_and_h5_attribution/execution_r1/REPORT.md) · [主窗口与逐日图](pending/54_dynamic_reserve_and_h5_attribution/execution_r1/HISTORICAL.md) · [预登记](pending/54_dynamic_reserve_and_h5_attribution/README.md) · [交付指纹](pending/54_dynamic_reserve_and_h5_attribution/execution_r1/delivery.sha256)

- [EP53　500 万元现货账户的防守资产、调仓排期与储备回款](pending/53_spot_defense_and_cash_allocation/README.md) 第 2 版的 18 本历史账户已执行并核账，连续轨重放至 2026-10-08，前瞻待首个合格交易日。[执行报告](pending/53_spot_defense_and_cash_allocation/execution_r1/REPORT.md) 比较五袖与十袖、同额现金与防守 ETF，以及 P00 回原腿和逐袖领取。第二版冻结走廊按席分款、逐请求回款步序、季度急跌与前瞻凭据，并保留第一版原件。[机器登记](pending/53_spot_defense_and_cash_allocation/config.yaml) · [登记指纹](pending/53_spot_defense_and_cash_allocation/registration.sha256)

- [EP52　500 万元现货账户的回撤控制](pending/52_spot_drawdown_controls/README.md) 已完成两相位的 224 本主登记账户与 8 本动态留现补充账户。覆盖双腿股票预算、选股与排期、账户水线、独立现金及场内国债、短融和黄金 ETF。[补充登记](pending/52_spot_drawdown_controls/PARKING_REGISTRATION.md) · [完整结果](pending/52_spot_drawdown_controls/execution_r1/REPORT.md) · [核验回执](pending/52_spot_drawdown_controls/execution_r1/results/completion.json) · [静态留现、动态减仓与 P00 划款评审](reviews/ep52_cash_drawdown/REVIEW.md)

- [EP51　500 万元 H5 目标仓位、调权带宽与第一段回撤](pending/51_h5_weight_bandwidth_and_drawdown/README.md) 第 1 版已登记，待执行。H5 目标仓位与走廊半宽双轴均从 0 扫至 50。比较固定、周度自动带宽和自然漂移，并用纯 Ridge 排期、同预算 H5 与父账昨收仓位对照追查第一段回撤。[机器配置](pending/51_h5_weight_bandwidth_and_drawdown/config.yaml) · [登记指纹](pending/51_h5_weight_bandwidth_and_drawdown/registration.sha256)

- [EP50 小本金两步自筹执行、日线执行情景与 2,000 万连续双腿前瞻影子协议](pending/50_two_step_execution_and_shadow_book/README.md) 已完成[首轮执行报告](pending/50_two_step_execution_and_shadow_book/execution_r1/REPORT.md)、[后续登记](pending/50_two_step_execution_and_shadow_book/FOLLOWUP_REGISTRATION.md)、[后续 500 万元收盘两步执行报告](pending/50_two_step_execution_and_shadow_book/followup_r1/REPORT.md)与[完整评审](reviews/ep50_and_followup_execution/REVIEW.md)。首轮 200 万元和 500 万元早盘两步的正式状态均为 `blocked_missing_intraday_source`。评审建议降低 200 万元档后续投入的优先级。2,000 万元 P2 前瞻协议已签收。续作 500 万元收盘两步日线代理在漂移和带宽下均通过五项登记门控，主相位终值分别为 985.56 万元和 1,028.11 万元。真实尾盘执行仍待逐券回执验证。

- [EP49 小本金袖浓缩、高价替补与昨收封单执行](pending/49_small_capital_sleeve_concentration/README.md) 已完成[首轮执行报告](pending/49_small_capital_sleeve_concentration/execution_r1/REPORT.md)与[跨实验复评](reviews/ep48_followup_ep49_execution/REVIEW.md)。昨收封单禁回用同场卖款使两档成交率降至约 43% 未过验收；同开盘消融验证 500 万元 C5 浓缩可消除低佣磨损并满足机构账保真度门槛。

- [EP48 剔除 Alpha101 高非流动性头部股与 Ridge78 单账融合](pending/48_ridge_alpha101_liquidity_fusion/README.md) 已完成[第 2 版历史执行报告](pending/48_ridge_alpha101_liquidity_fusion/execution_r2/REPORT.md)与[结项评审](reviews/ep48_post_execution/REVIEW.md)。2,000 万元单账 B 相对双腿 M2 的 67 月费后差为 −1.41 bp/月（95% 区间 [−21.08, +15.01]），未过非劣提名门槛。相对线性融合改善 +25.50 bp/月；500 万元 B 两段的全计划成交率为 86.17%、85.81%。[修订说明](pending/48_ridge_alpha101_liquidity_fusion/REVISION_2.md) · [执行记录](pending/48_ridge_alpha101_liquidity_fusion/execution_r2/results/run_register.csv)

- [EP47 沪深300选股的流动性特征与费后收益](pending/47_ridge_liquidity_csi300/README.md) [修订 2](pending/47_ridge_liquidity_csi300/REVISION_2.md)（[第 1 版原件](pending/47_ridge_liquidity_csi300/revisions/1/README.md)）已完成[历史执行报告](pending/47_ridge_liquidity_csi300/execution_r2/REPORT.md)。500 万元主账 67 个完整月 `B − A` 为 −2.29 bp/月（区间 `[−26.23, +18.02]`），中盘迁移与重训亦为负，未达前瞻提名条件；`H1` 揭示 `Alpha101 H5` 前十名中高非流动性组在后五日剧烈反转（`−35.23 bp`），低冲击组十日持续为正。[机器登记](pending/47_ridge_liquidity_csi300/config.yaml) · [论文原文](pending/47_ridge_liquidity_csi300/1-s2.0-S0304405X21003743-main.pdf)

- [EP46 沪深300 Ridge78 前瞻与 Alpha101 H10／Top30](pending/46_forward_ridge_alpha101_h10/README.md) [修订 2](pending/46_forward_ridge_alpha101_h10/REVISION_2.md) 的[执行报告](pending/46_forward_ridge_alpha101_h10/execution_r2/REPORT.md)与[后续第 2 版 12 项执行报告](pending/46_forward_ridge_alpha101_h10/followup_v2/REPORT.md)已落盘。项目费率下，新 H10/Top30 减原 H5/Top10 为 −71.79 bp/月；留出行业主检验 `I2`（+0.45 bp/月）、单账秩融合 `M5`（−22.67 bp/月）及缩短训练窗口 `R2`（−42.52 bp/月）均未过线，日线最低可行档为 `Rbuf` 500 万元、组合 2,000 万元。[机器协议](pending/46_forward_ridge_alpha101_h10/config.yaml) · [后续登记第 2 版](pending/46_forward_ridge_alpha101_h10/FOLLOWUP_REGISTRATION_V2.md)（[第 1 版原件](pending/46_forward_ridge_alpha101_h10/FOLLOWUP_REGISTRATION.md)）

- [EP45 沪深300多头端选因子与仓位控制 · 执行报告](pending/45_alpha101_long_leg_and_exposure/REPORT.md) 修订 2 已完成历史回放。67 个完整月中，A1 相对覆盖匹配 RankIC 为 −25.80 bp/月；B1 相对同暴露固定账为 −0.88 bp/指数下跌日，两项区间均跨零。2022、2023 年 AB1 净收益 −11.08%、−6.79%。前瞻成熟窗口 0。[逐年账户](pending/45_alpha101_long_leg_and_exposure/outputs/annual.csv) · [预登记](pending/45_alpha101_long_leg_and_exposure/README.md) · [后续七项执行报告](pending/45_alpha101_long_leg_and_exposure/followup_r2/REPORT.md)。后续回放中 C1 月均指数超额 +72.35 bp，局部 Z2 组合未过线，三条弱年策略均未同时保住 2022、2023 年本金。

- [EP44 Alpha-R1 日频复现与跨年回测](pending/44_alpha_r1_daily_pit/REPORT.md) 沪深300数值近邻的 2025 年表现及 67 个完整月已复核。[逐年账户](pending/44_alpha_r1_daily_pit/extensions/annual_reset_alpha101_h5/REPORT.md) · [EP45 的评审依据](pending/44_alpha_r1_daily_pit/extensions/attribution_review/REPORT.md)

- [EP43 精简合分、分时标签、连续权重与基本面锚](pending/43_rank_blend_sessions_turnover_fundamentals/README.md) 2026-11-27 已完成20项历史执行。四个主检验均未达到推进条件，800严格基本面行业覆盖不足。[执行结果](pending/43_rank_blend_sessions_turnover_fundamentals/REPORT.md) · [机器登记册](pending/43_rank_blend_sessions_turnover_fundamentals/config.yaml)

- [EP42 绝对量纲、市场状态与 Ridge／树的选股收益](pending/42_regime_ridge_tree_alpha/REPORT.md) 修订2已执行23个一级编号和方向1–4全部22个子项。沪深300按状态调权相对同季静态，67个完整月平均 −1.29 bp/月，95%区间 [−3.79，+0.85]。含分域重训、盈利归因和事件条件覆盖。[逐项结果](pending/42_regime_ridge_tree_alpha/run_register.csv) · [方向1–4子项](pending/42_regime_ridge_tree_alpha/subtrials.csv)

- [EP41 沪深300与中证800的周至月度选股 Alpha](pending/41_csi300_csi800_weekly_monthly_alpha/README.md) 已执行19项登记实验与准入核查。中证800头部对候补为+35.47 bp/月，沪深300树补位对 Ridge 顺位为−1.19 bp/月，两项95%区间均跨零。[执行总报告](pending/41_csi300_csi800_weekly_monthly_alpha/REPORT.md)。[研究目标与检验口径](pending/41_csi300_csi800_weekly_monthly_alpha/GOAL.md)

- [EP40 综合实验报告](pending/40_csi300_d10_reward_penalty/EP40_FULL_REPORT.md) 汇总赢家奖惩、LightGBM 过拟合检验、逐年费后收益、逐股归因及中证800迁移与重训。沪深300有限换股错峰账户累计领先 Ridge 5.27 个百分点，中证800未复现。

- [EP39 突破延续与超跌续跌](pending/39_curated_breakout_oversold_cases/README.md) 完成两本真实案例册、23季训练、两池账户和形态内排序检验。精选训练在两池两个区间的全池账户均落后等量随机均值。[首轮训练实测](pending/39_curated_breakout_oversold_cases/TRAINING_REPORT.md)
  - [超跌数据修正与原持仓复测](pending/39_curated_breakout_oversold_cases/revision1/REPORT.md) 收录自然样本、两类风险预测、实付订单以及替补收益；两池后段每十日分别落后原账户3.75、3.62 bp。

- [EP38 沪深300周度至月度 Alpha 研究：第1–133轮总结](pending/38_csi300_weekly_monthly_alpha_discovery/ALL_EXPERIMENTS.md)（已暂停）。

- `pending/01_data_prepare_pit_largecap_akshare_qlib_v0`: prepare the PIT
  large-cap A-share universe and Qlib daily data cache from AkShare.


---

## 当前研究索引（2026-10-21）

下表对应 `topics/02_AFML_BIG_WINNER/experiments/pending/` **已存在的研究目录**。历史产物存放在 `pending` 是现有目录习惯，不代表全部未执行；实验是否完成、是否被阻断以及是否授权使用，以每个Episode的原始报告为准。

总体叙事见 [研究日志](../research_log.md)，当前证据与关闭路线见 [研究结论](../research_conclusions.md)。

| EP | 研究方向 | 证据状态摘要 |
| --- | --- | --- |
| 01 | PIT/Qlib 数据地基 | 已完成，但ST/报价覆盖有偏差 |
| 02 | Winner生命周期画像 | 后验持续/修复结构明确 |
| 03 | 可观测入场锚点 | 匹配覆盖不足，entry不授权 |
| 04 | 高召回事件 | 召回与真正可交易桥接不一致 |
| 05 | PIT Top400/Top100 | 活跃证券源缺口，代理股票池 |
| 06 | Top-N重做生命周期 | 大样本确认路径特征，仍为后验 |
| 07 | 多通道候选 | E1召回强，重复通道拖密度 |
| 08 | Risk-on/Transition | Risk-on有拒绝排序线索，未过cost/retention；Transition不稳 |
| 09 | Fast-fail标签/特征 | 有局部AUC，无可支持的过滤规则 |
| 10 | Layered rejector | 冷却去重可用；winner-safe gate未通过 |
| 11 | Archetype / 两阶段观察 | 错误入场减少，但现金与机会成本抵消 |
| 12 | C0/State-change | 稀疏更优，事件precision不足 |
| 13 | Native event/survival | 有机会信息，防御动作净效用失败 |
| 14 | 稀疏事件效用 | 50bps same-event utility未通过 |
| 15 | Winner路径标签 | 事后形态可分，PIT形态不支持 |
| 16 | 顺序持有 | Survival可分，continuation效用失败；主线关闭 |
| 17 | Oracle Action Value | 未来信息Oracle有上限；不是交易策略 |
| 18 | Payoff-state representation | 排序无法转换为正行动效用 |
| 19 | PIT entry / 双尾 | 右尾与左尾一起增大；无已确认入场Alpha |
| 20 | OHLCV/残差动量 | 部分历史排序线索，样本/稳定性阻断 |
| 21 | REAKA/DRC | 已密封21C late失效；21F仅暂定，反向验证未做 |
| 22 | 实盘经验机制拆解 | 仅计划与需求，未发现正式实证结题 |
| 23 | RD-Agent-Quant | GRU对MLP有增量，未优于股票池等权 |
| 24 | 完整收益概率分布 | 167候选未过原验收；经济价值不稳 |
| 25 | 分布增量 | 估值+财务6月CRPS差于简单基线 |
| 26 | 6月重大亏损概率 | M_R风险排序有效的历史线索，校准漂移 |
| 27 | 市场/行业/公司风险分层 | Full对RMI局部增量，对M_R无总体优势 |
| 28 | 文献机制迁移 | L2风险结构线索，主Brier不确定；退市报价恢复非总收益闭合 |
| 29 | 全局/同行/个股适配 | GI极小增量；联合GPI不优于G |

正式报告快捷入口：

- [EP17 Oracle](pending/17_oracle_action_value_upper_bound_diagnostic/outputs/publishable/reports/ep17_oracle_action_value_diagnostic_report.md)
- [EP19 总结](pending/19_entry_universe_pit_tradability_preflight/outputs/publishable/reports/episode_19_final_report.md)
- [EP21 已密封复现](pending/21_residual_enhanced_koopman_auto_encoder_v0/outputs/21C_full_reaka_pit_proxy_replication_v4_detailed_report_cn.md)
- [EP23 完整报告](pending/23_rdagent_quant_pit_replication_v0/EP23_rdagent_quant_pit_replication_full_report_cn.md)
- [EP24 研究报告](pending/24_conditional_return_distribution_exploration/EP24_research_report.md)
- [EP25 结论](pending/25_incremental_distribution_validation/final_conclusion.md)
- [EP26 结论](pending/26_left_tail_probability_validation/final_conclusion.md)
- [EP27 结论](pending/27_hierarchical_tail_risk_attribution/final_conclusion.md)
- [EP28 结论](pending/28_literature_guided_tail_risk/reports/final_conclusion.md)
- [EP29 结论](pending/29_global_stock_adaptation/reports/final_conclusion.md)

研究结论的最低证据要求：相同可用PIT信息、相同股票/预测日期与标签、竞争性简单基线、重叠标签的时间依赖、真实执行成本及机会成本；反复使用的历史测试集不得重新包装为独立前瞻样本。

## EP30 数据地基补充（2026-10-21）

[30_pit_data_foundation_v1](pending/30_pit_data_foundation_v1/README.md)：D2版本化事实/查询/标签基础、全缓存覆盖普查、真实财报首次/更正回放、D0/D1/D2桥接及受阻裁决。完整历史全市场PIT、权益/退市结算和可执行总收益仍BLOCKED；工程测试通过不升级为数据READY。EP01—EP29原始结论不改写。


EP30 追加 [D2 v2 实际补数](pending/30_pit_data_foundation_v1/reports/backfill_v2.md)（2026-10-21）：独立数据与冻结快照；保留v1及所有旧模型、预测、收益和研究裁决。


2026-10-21：[D2-v3原始资格与权益补数](pending/30_pit_data_foundation_v1/reports/pit_v3.md)追加发布：原文状态、退市权益与扫描件候选、财报版本链和全月份严格标签；全量PIT/执行/终值仍受阻，旧研究结论保留。


2026-10-21：EP30 追加 D2-v4，三组原件证明的连续代码变更修复重复身份及误报退市，删除155个重复证券月；退市披露代码桥接85家，原缺年报期66→43，重建6309144条严格标签，严格已知仍为0。79项测试通过；旧研究与三版封存保留。详见[本轮报告](pending/30_pit_data_foundation_v1/reports/pit_v4.md)。


2026-10-22：EP30 追加 D2-v5，按用户指定将当前收益标签统一为前复权价格变化推断。原 D2 主行情确认未复权；新生成10541309行前复权开收盘可用报价，6309144行标签中6007218行可推断；24只证券的跨供应商复权差异单列标记。旧严格结果保留，未知退市终值不填零。详见[本轮报告](pending/30_pit_data_foundation_v1/reports/pit_v5.md)。

## EP31 量价八假说验证（2026-10-22，已立项 / 未执行）

[EP31 GOAL](pending/31_price_volume_hypotheses_oos_walk_forward/GOAL.md)：基于 EP30 D2-v5 检验 H01/H02/H03/H07/H09/H10/H11/H12；强制 nested purged OOS、按季 expanding/rolling walk-forward、标签成熟性、历史 proxy 与真正前瞻区分。H09 无逐笔数据则 BLOCKED，不伪造。当前仅创建研究合同和执行入口，尚无实证结果。

## EP37 动量与反转联合 Alpha（2026-11-18）

[EP37报告](pending/37_momentum_reversal_joint_alpha_h10/outputs/publishable/reports/REPORT.md)：完成216个简单模型、十分组、固定H10的270条账户分支及六项主检验，未确认稳定独立Alpha。主J_R与A_R净年化约−11.84%和−11.85%，均为停牌估值代理；严格报价受阻、风格覆盖及前瞻边界保留。20项测试、4171项核验通过，EP36原研究保留。[研究合同](pending/37_momentum_reversal_joint_alpha_h10/GOAL.md)

追加[原78特征与RankIC训练](pending/37_momentum_reversal_joint_alpha_h10/extensions/original78_rankic_20261118/outputs/REPORT.md)：按用户要求恢复EP36全部78项特征和每周训练样本，完成72个季度模型。同一H10主区间，RankIC目标模型RankIC 0.0552、D10代理净年化−1.69%；原收益MSE对照为0.0406、+0.11%，收益秩MSE对照为0.0692、+2.81%。原E1预测精确复现，排序改善尚未证明净收益增量或独立Alpha，原实验结果完整保留。
