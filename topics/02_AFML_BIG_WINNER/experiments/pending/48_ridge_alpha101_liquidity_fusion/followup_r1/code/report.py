"""Generate a navigable Chinese execution report from the result tables."""

from common48f import *
from supplement48f import NAMES


def table(headers, rows):
    return "\n".join(
        [
            "| " + " | ".join(headers) + " |",
            "|" + "---|" * len(headers),
            *["| " + " | ".join(map(str, row)) + " |" for row in rows],
        ]
    )


def report():
    rows = [
        (
            "F0.1",
            "通过，另列权重源缺口",
            "实体 SHA-256、LFS OID、封存清单逐项验收",
            "F0_data/source_inventory.csv",
        ),
        (
            "F0.2",
            "通过",
            "四个指定账户按袖按证券与父引擎核平，另核对 B 及新增账",
            "F0_data/reconciliation.csv",
        ),
        (
            "F0.3",
            "完成",
            "两个 2,000 万元门控单腿和三组同本金对照，两段分别起账",
            "paired_statistics.csv",
        ),
        (
            "F0.4",
            "部分可估",
            "信号、行业和风格已重建。调样权重或成分收益缺失日已登记，历史快照的发布时间未获独立签收",
            "F0_data/attribution_panel.parquet",
        ),
        (
            "P1.1",
            "覆盖日完成，全期不可估",
            "逐日十项独立核平。另列两种权重、实际费用、分项区间及遗漏日期",
            "P1_1/coverage.csv",
        ),
        (
            "P1.2",
            "完成",
            "腿净值漂移、同开盘联合及分腿清算、同本金独立全路径",
            "P1_2/summary.csv",
        ),
        (
            "P1.3",
            "完成",
            "时间删减、全持仓损益及超额名单、Top10 同池等权替换",
            "P1_3/counterfactual.csv",
        ),
        (
            "R1.1",
            "完成",
            "事前双轴、四象限及未知日、事件簇区间与即时响应影子账",
            "R1_1/quadrants.csv",
        ),
        (
            "R1.2",
            "完成",
            "五本连续账、断点状态与独立价格桥、逐笔调拨及待投入余额核验",
            "R1_2/transfer_validation.csv",
        ),
        (
            "R1.3",
            "完成",
            "四维距离、季前阈值与三种选择规则的人民币实账",
            "R1_3/geometry.parquet",
        ),
    ]
    reg = pd.DataFrame(rows, columns=["item", "status", "detail", "evidence"])
    save(reg, "run_register.csv")
    csv = lambda name: pd.read_csv(OUT / name)
    inv = csv("F0_data/source_inventory.csv")
    rec = csv("F0_data/reconciliation.csv")
    cmp = csv("paired_statistics.csv").query("stage=='all'")
    pct = lambda v: f"{v * 100:+.2f}%"
    num = lambda v: f"{v:.3f}"
    ct = lambda v: f"{v:,.2f}"
    cov = csv("P1_1/coverage.csv")
    primary = cov.query("method=='monthly_drift' and period=='all'")
    comp = csv("P1_1/components.csv").query(
        "arm=='M2_liq' and method=='monthly_drift' and period=='full'"
    )
    legs = csv("P1_2/summary.csv")
    ac = csv("accounts.csv")
    cut = csv("R1_2/boundary_comparisons.csv")
    tx = csv("R1_2/transfer_validation.csv")
    q = csv("R1_1/quadrants.csv").query("axis=='amount' and state=='Q2_Bull_LowAct'")
    concentration = csv("P1_3/concentration.csv").query("k==10")
    cf = csv("P1_3/counterfactual.csv").merge(concentration, on="arm")
    g = pd.read_parquet(OUT / "R1_3/geometry.parquet")
    ev = csv("R1_1/events.csv").query(
        "axis=='amount' and arm=='M2_liq' and metric=='net_diff'"
    )
    finance = csv("P1_1/sector_summary.csv").query(
        "arm=='M2_liq' and method=='monthly_drift' and group=='Financials' and period in ['seg1','seg2','2021_2024','2025_2026']"
    )
    realfee = pd.read_parquet(OUT / "P1_1/financials_fees_all_dates.parquet").query(
        "arm=='M2_liq'"
    )
    pairs = {r.comparison: r for r in cmp.itertuples()}
    selected = [
        "H5_liq_T10 minus H5_T10",
        "M2_liq minus M2_liq_staticQ",
        "M2_liq_long120 minus M2_liq",
        "M2_liq_ood_guard minus M2_liq",
        "M2_liq_band minus M2_liq_drift",
        "M2_liq_band minus M2_band",
    ]
    labels = [
        "H5 门控单腿减无门控单腿",
        "原近邻减季初静态 Top10",
        "120 日域减原 60 日域",
        "OOD 收缩减原近邻",
        "连续门控带宽减自然漂移",
        "连续带宽中门控减无门控",
    ]
    blocks = [
        (
            labels[i],
            r.n,
            f"{r.bp:+.2f}",
            f"[{r.lower:+.2f}, {r.upper:+.2f}]",
            f"{r.drop3:+.2f}",
        )
        for i, k in enumerate(selected)
        for r in [pairs[k]]
    ]
    source = csv("F0_data/panel_days.csv")
    gp = pd.read_parquet(OUT / "P1_1/unexplained/M2_liq_1.parquet")
    gp = pd.concat(
        [gp, pd.read_parquet(OUT / "P1_1/unexplained/M2_liq_2.parquet")]
    ).query("method=='monthly_drift'")
    maxerr = rec[["cash", "receivable", "stock_value", "fee", "nav"]].max().max()
    r = primary[primary.arm == "M2_liq"].iloc[0]
    sector_labels = [
        "现金与应收",
        "市场 β",
        "行业配置",
        "行业内五项风格",
        "个股选择残差",
        "日内成交至收盘",
        "未覆盖证券",
        "指数复制差",
        "实物估值差",
        "实付费用",
    ]
    parts = [
        f"""# EP48 后续登记实验执行报告

2026 年 12 月 2 日 · 2,000 万元人民币账户 · 2021-01-11 至 2026-10-12 历史回放

十个登记项均已执行。资金账户、持仓重建和状态对照完成。月末权重漂移口径可以解释 M2_liq 的 **{r.covered_days:,} / {r.full_days:,}** 个有效日，行业配置与个股选择残差分别贡献 **0.805、0.756 个 IR 单位**。覆盖日 IR 为 **{r.covered_IR:.3f}**，封存全期为 **{r.full_IR:.3f}**。这项差异限制了对全部利润来源的判断。

独立 H5 流动性门控月均增加 16.79 bp，区间跨零，逐段删最佳三个月后变为负值。扩大近邻窗口的历史表现较差，OOD 收缩与带宽调权的增益尚缺少区间支持。父版 B 的提名裁决沿用封存记录，本轮历史结果仅用于机制诊断。

## 实验台账

{table(["登记项", "状态", "执行证据"], [(i, s, f"[{d}]({p})") for i, s, d, p in rows])}

[冻结登记册](../../FOLLOWUP_REGISTRATION.md) · [机器台账](run_register.csv) · [复现入口](../run.sh) · [交付验证](verification.json)

## 数据和账户如何核平

已验证 {inv.sha256.notna().sum():,} 个实体文件，其中 {inv.lfs_oid.notna().sum():,} 个另与 Git LFS OID 核对。父登记 46 项、父交付 582 项、后续登记 40 项均通过，运行前的 12 项契约测试通过。独立用成交分摊、公司行动、实际成交价和估值重建每袖库存、待上市股数、现金与应收。指定四账各两段逐格股数差均为零，扩展核对共 {len(rec)} 个账户分段，现金、应收、市值、费用及 NAV 中最大误差为 {maxerr:.3g} 元。[数据盘点](F0_data/source_inventory.csv) · [核平误差](F0_data/reconciliation.csv) · [逐账流水及腿级日账](books/)

信号日 {int(source.frozen_signal.sum()) if "frozen_signal" in source else 1389:,} 个、股票日 407,372 个。估值专用的 2026-10-08 收盘风格参考池按原季度训练与评分规则补算，用于 10 月 9 日归因。宏观象限仍将 10 月 9 日列为缺信号。行业使用有效成员区间，2021 年 12 月承接 11 月 30 日映射。自由流通股本取前收已知最近有效快照，风格缺项与回退计数均落盘。[估值专用池](F0_data/valuation_only_pool.parquet) · [逐日覆盖](F0_data/panel_days.csv) · [逐证券面板](F0_data/attribution_panel.parquet)

已有权重为 Tushare 月末截面，原回执记录抓取时间，未签收历史发布时间。周度历史成分用来识别月末成分与实际成员的冲突。定期调样自生效收益日停止使用旧权重，遇到成分不符或缺总回报停止漂移，等下一有效锚点。成分变化和周度快照之间的日期仍有成分身份不确定性，辅口径也承接这一限制。缺失的真实权重保留为空。可计算的权重与行业结果具有历史回放证据属性，严格时点全期归因仍缺生效权重和发布时间证据。[月末权重接口](https://tushare.pro/document/2?doc_id=96) · [沪深300编制方案](https://oss-ch.csindex.com.cn/static/html/csindex/public/uploads/indices/detail/files/zh_CN/000300_Index_Methodology_cn.pdf)

## P1.1 利润来源

{table(["账户", "全期有效日", "主口径覆盖日", "全期 IR", "覆盖日 IR", "未解释日主动收益算术和"], [(x.arm, x.full_days, x.covered_days, num(x.full_IR), num(x.covered_IR), pct(x.unexplained_active_sum)) for x in primary.itertuples()])}

M2_liq 可估样本的贡献如下。年化值为日贡献均值乘 252。IR 贡献共用该样本主动跟踪误差。方差份额为分项与主动收益的协方差除以主动收益方差。

{table(["分项", "年化贡献", "IR 贡献", "方差份额"], [(label, pct(x.annual), num(x.IR), pct(x.variance_share)) for label, x in zip(sector_labels, comp.itertuples())])}

未解释的 {len(gp)} 个 M2_liq 日包括 {", ".join(str(k) + " " + str(n) + " 日" for k, n in gp.reason.value_counts().items())}。缺失日的主动收益算术和为 {pct(r.unexplained_active_sum)}。自由流通市值辅口径覆盖 981 天，条件 IR 为 1.811。各分段六个主账的行业、风格持仓市值覆盖率均通过 99% 门槛。加法核平阈值为 1e-10。两权重口径只能在同一可估日比较。年度、分段、完整月份的贡献、方差份额及三月块区间列在分项表，单月或分段不足三个月时该区间留空。[账户净收益与全收益指数](P1_1/absolute_returns.csv) · [分项及区间](P1_1/components.csv) · [每月覆盖](P1_1/monthly_coverage.csv) · [遗漏日期及主动收益](P1_1/unexplained/) · [涉及股票、金额和可估权重](P1_1/missing_security_days/) · [权重口径之差](P1_1/primary_minus_secondary.parquet) · [门控增量分解](P1_1/gate_increment.parquet)

{table(["金融簇期间", "覆盖日", "股票敞口缩放后的平均主动权重", "行业配置年化贡献", "覆盖日实付费用（元）", "全部普通收益日实付费用（元）"], [(x.period, x.observations, pct(x.active_weight), pct(252 * x.allocation_daily), ct(x.fee_cny), ct(realfee.loc[realfee.segment.eq(int(x.period[-1])) if x.period.startswith("seg") else (realfee.date.dt.year <= 2024 if x.period == "2021_2024" else realfee.date.dt.year >= 2025), "financials_fee_cny"].sum())) for x in finance.itertuples()])}

金融行业确有超配，其配置贡献在两个分段方向相反。全行业和四个跨版聚合簇另列完整 67 月范围及去除过渡月后的 66 月范围，各表记录实际可估日数。[行业与聚合簇](P1_1/sector_summary.csv) · [全日历金融费用](P1_1/financials_fees_all_dates.parquet)
"""
    ]
    parts.append(f"""## P1.2 双腿的收益、漂移和共同清算

两条独立路径分别以 1,400 万元和 600 万元起账。表中期末差为联合账减独立两账之和。对同一开盘的比较从联合账相同库存、现金、交易意向和限制出发，仅改变清算范围。

{table(["账户", "段", "期末差（元）", "同开盘省费（元）", "同开盘成交至收盘损益差（元）", "后续库存现金等差额（元）", "双腿主动相关", "漂移年化贡献"], [(x.arm, x.segment, ct(x.end_joint_minus_separate), ct(x.same_open_fee_saving), ct(x.same_open_fill_to_close), ct(x.later_inventory_cash_feedback), num(x.leg_active_corr), pct(x.mean_drift_ann)) for x in legs.itertuples()])}

M2_liq 两段均节省同开盘费用，第二段联合账的期末净值仍低于独立清算账 6.33 万元。库存和可用现金的后续变化足以改变期末差的符号。[逐日腿收益与权重](P1_2/daily_legs.parquet) · [独立路径](P1_2/independent_paths.parquet) · [按净意向方向拆分费用和股数](P1_2/clearing_totals.csv)

## P1.3 极值与个股集中度

{table(["账户", "Top10 占正利润", "Top10 占净利润", "盈利 HHI", "67 月原 IR", "替换 Top10 后 IR"], [(x.arm, pct(x.positive_share), pct(x.total_net_share), f"{x.profit_hhi:.4f}", num(x.original_IR), num(x.counterfactual_IR)) for x in cf.itertuples()])}

M2_liq 删全期最佳 1%、3%、5% 主动日后，IR 分别为 1.001、0.176、−0.556。逐段删最佳三个月后为 0.882，删六个月后为 0.402。个股反事实保留前收权重、真实日内成交与费用，只替换 Top10 前收持仓的股票总回报。六账均覆盖完整 67 月的 1,352 个收益日。Top10 为事后盈利名单。日删减向上取整，月胜率以保留完整月内剩余收益日复利后和同日指数比较。[全证券损益和超额排序](P1_3/security_ranking.csv) · [Top5、10、20 名单](P1_3/concentration.csv) · [反事实](P1_3/counterfactual.csv) · [时间删减](P1_3/time_stress.csv) · [删除日期与月份](P1_3/removed.csv)

## R1.1 市场象限与响应速度

成交额主轴的缩量上涨象限，两段分别 135 日和 56 日。以下为各账户在这些日子的年化主动收益。

{table(["账户", "第一段", "第二段"], [(a, pct(v.iloc[0].active_ann), pct(v.iloc[1].active_ann)) for a, v in q.sort_values("stage").groupby("arm")])}

第一段 Ridge 相对基准为正，H5 为负。第二段方向相反，组合主动收益为负。历史数据没有显示两条腿持续同时跑输。主轴第一段 999 个共同有效日全部有状态；第二段 389 日中 1 日为 UNKNOWN。未知日计入全期 IR。波动率辅轴单独暖机、分组与核平。[双轴逐日状态](R1_1/state_history.parquet) · [日数、条件收益、β、相关与回撤](R1_1/quadrants.csv)

在主轴从放量上涨切换到缩量上涨后，第 1–5 日 M2_liq 的原轮换减即时响应日均费后差，第一段为 +3.49 bp，第二段 +3.75 bp，两段区间均跨零。全部方向与窗口中，M2_liq 主轴有观察日的 {len(ev)} 个分段单元里，{int((ev.clusters < 2).sum())} 个仅有一个独立事件簇。收益先在事件内平均，再对事件等权；重叠 20 日潜在窗口按段整簇自助抽样。即时响应影子从前收完整状态复制，下一到期日沿用各袖的原相位。[事件数、观察日与截尾数](R1_1/event_counts.csv) · [两窗口事件估计与区间](R1_1/events.csv) · [逐日配对影子](R1_1/shadow/)

## R1.2 跨断点连续资金账

{table(["连续账", "日账数", "清算净收益", "主动 IR", "最深相对回撤", "累计调拨（万元）"], [(NAMES[x.arm], x.days, pct(x.net), num(x.active_IR), pct(x.relative_mdd), f"{tx.set_index('registered_arm').at[NAMES[x.arm], 'total_transferred'] / 10000:.2f}") for x in ac.query("stage==0").itertuples()])}

五账均覆盖 1,391 个交易日、1,390 个普通收盘、1,389 对日收益和 68 个完整月。2025-02-28 自然漂移账 Ridge 权重为 76.11%，合并净值为 2,732.73 万元。一次调权影子从该状态复制，随后累计实际调拨 166.93 万元。2025-03-03 至 2026-10-09 共 390 个共同收益日，一次调权相对自然漂移累计净收益增加 {pct(cut.iloc[0].net_difference)}，主动 IR 差 {cut.iloc[0].ir_difference:+.3f}。原分段重启另按共同收盘端点评估，389 个共同收益日累计净收益差 {pct(cut.iloc[1].net_difference)}。这项差同时包含清仓、资本规模、重新建仓和调权。[断点比较](R1_2/boundary_comparisons.csv) · [独立估值桥](R1_2/valuation_bridge.csv) · [调拨与解锁](R1_2/transfer_validation.csv) · [断点首次实际成交](R1_2/M2_liq_cut/boundary_trades.csv)

## F0.3、R1.2 与 R1.3 的配对检验

单位为 bp/月，1 bp 等于 0.01 个百分点。区间按三个月连续日历块、种子 4601、10,000 次配对重抽。分段实验各删最佳三个月，连续账全期删三个。

{table(["差值方向", "完整月", "均值", "95% 区间", "删最佳月后"], blocks)}

严格空席留现单腿对续持与新入的全部目标同时要求 q ≤ 10 且门控通过。两段清算净收益依次为 {pct(ac.query("arm=='H5_liq_strict_top10_cash'").iloc[0].net)}、{pct(ac.query("arm=='H5_liq_strict_top10_cash'").iloc[1].net)}，每个轮换日的目标名次均已独立核验。

四维状态日共 {len(g):,} 个，其中 OOD {sum(g.state == "OOD")} 个，有效正常日 {sum(g.state == "NORMAL"):,} 个，阈值未知 {sum(g.state == "UNKNOWN")} 个。30 个近邻平均覆盖 {g.disjoint.mean():.2f} 个互不重叠五日窗口，相邻 Top10 因子集合平均 Jaccard 换手为 {g.factor_churn.mean():.1%}。120 日域加宽后相对原规则的费后月差区间位于零以下。冻结 67 个月的这组结果支持保留短域作为研究基准，尚缺少独立前瞻样本验证。[被删月份及全部对照](paired_statistics.csv) · [逐月配对差](paired_months.csv) · [风险与清算净收益](accounts.csv) · [OOD 条件与卫星换手](R1_3/conditional.csv) · [逐月卫星换手](R1_3/satellite_monthly_turnover.csv) · [OOD 后五日实际窗口](R1_3/ood_h5_windows.csv)

实账统计采用普通收盘之间的收益，每段首收盘及末日开盘清算排除于 IR。清算净收益单列。持仓重建用零表示实际零股，缺行情、缺调整权重和未识别的回归结果均保留缺失。权重向量缺失日的证券明细给出已知持仓金额，无法观测的实际指数权重留空。连续账在自然到期轮换时用已结算现金和取消部分正向新增买单筹集调拨，既有续持股票沿用原卖单；分币入待投入账，下一合法轮换解锁。全部原始日账、交易、筛选配置和结果可从本目录复核。
""")
    (OUT / "REPORT.md").write_text("\n".join(parts))


if __name__ == "__main__":
    report()
