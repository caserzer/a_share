"""Render the independent Chinese results report directly from the audited tables."""

import json
import numpy as np
import pandas as pd
import matplotlib

matplotlib.use("Agg")
import matplotlib.pyplot as plt
from f0 import E46, ROOT

R = ROOT / "execution_r2/results"
CAP = 20000000


def read(name):
    return pd.read_csv(R / (name + ".csv"))


def table(header, rows):
    return "\n".join(
        [
            "| " + " | ".join(header) + " |",
            "|" + "|".join(["---"] * len(header)) + "|",
            *["| " + " | ".join(map(str, row)) + " |" for row in rows],
        ]
    )


def pct(x):
    return f"{100 * x:.2f}%"


def signed(x):
    return f"{x:+.2f}"


def chart():
    d = pd.read_parquet(R / "risk_daily.parquet")
    plot, axes = plt.subplots(
        1, 2, figsize=(11, 4), gridspec_kw={"width_ratios": [1.7, 1]}
    )
    for seg, ax in enumerate(axes, 1):
        select = d[(d.capital == CAP) & (d.segment == seg)]
        for arm, color in [
            ("A", "#2a6b9a"),
            ("B_lin", "#bcb6ad"),
            ("M2", "#c76c32"),
            ("B", "#147961"),
        ]:
            g = select[select.arm == arm]
            ax.plot(
                g.date,
                g.nav / 1e6,
                label=arm,
                color=color,
                linewidth=1.35 if arm in ["B", "M2"] else 0.9,
            )
        ax.plot(
            g.date,
            20 * g["index"] / g["index"].iloc[0],
            label="CSI 300 TR (rebased)",
            color="#444444",
            linestyle=":",
            linewidth=1.1,
        )
        ax.set_title(f"Segment {seg}")
        ax.set_ylabel("CNY million")
        ax.grid(alpha=0.2)
        ax.tick_params(axis="x", rotation=25)
    axes[0].legend(fontsize=8, frameon=False, ncol=2)
    plot.tight_layout()
    plot.savefig(R / "equity.png", dpi=160)
    plt.close(plot)


def run():
    ac = read("accounts")
    cs = read("comparisons")
    risk = read("risk")
    pnl = read("M1_pnl")
    gate = read("M1_gate_counts")
    decision = json.loads((R / "decision.json").read_text())
    assert (
        decision["historical"] == "not_nominated"
        and decision["capacity_5m"] == "criterion_not_met"
    ), "Review narrative against updated data"
    legacy = pd.read_csv(E46 / "followup_v2/results/E2a/metrics.csv")
    old = legacy[
        (legacy.arm == "mix")
        & (legacy.capital == 5000000)
        & (legacy.tariff == "full")
        & legacy.scope.isin(["seg1", "seg2"])
    ].copy()
    old["reproduced_rate"] = old.filled / old.planned_external
    np.testing.assert_allclose(old.reproduced_rate, old.fill_rate)
    old.to_csv(R / "F0/legacy_5m.csv", index=False)
    chart()
    parts = []

    def add(s):
        parts.append(s)

    add("# EP48 历史执行报告")
    add("2026-12-01 · 第 2 版登记 · 历史窗口止于 2026-10-12。")
    add(
        "**B 未获前瞻提名。** 在 2,000 万元账户的 67 个完整月中，B 相对同券商双腿 M2 的月均费后差为 **−1.41 bp**，双侧 95% 区间 **[−21.08, +15.01] bp**。登记同时要求均值 ≥0、下界 >−5 bp/月。离散席位和非流动性门控改善了原有单账融合，但 500 万元的成交瓶颈也仍在。[冻结登记](../README.md) · [逐条判定](results/decision.json)"
    )
    add("## F0　账户和数据复现")
    add(
        "冻结集合覆盖 1,389 个信号日、407,372 个股票日。原 Ridge 的打分行均可与 H5 配对。重新从逐日数据生成 Amihud 和 ADV，有限值分别有 407,350 和 407,351 个，与封存特征逐值相等。信号日期全部为对应执行开盘的上一交易日。[覆盖](results/F0/coverage.csv) · [特征复算](results/F0/raw_features_parity.csv)"
    )
    add(
        "三套单位本金账在两段的逐日净值和现金误差均为零。EP47 纯 A 三个本金档的原引擎逐表精确复现，再用本次通用引擎逐日核对 A 的净值、现金、持仓市值、应收及费用。EP46 的原 2,000 万元 mix 还复现了订单、袖分配、公司行动、袖现金和日账五张源表。[单位本金](results/F0/unit_parity.csv) · [人民币原账](results/F0/cny_parity.csv) · [通用引擎 A](results/F0/general_engine_A.csv) · [EP46 原始 M2](results/F0/legacy_parity.csv)"
    )
    add(
        "十五袖 M2 每日分别在原开盘状态切换方向限制、整手与费用、现金反馈、目标与价格，再从同一前收盘状态切换公司行动时钟，最后与新账实际滚入的库存和现金比较。每个阶段留存逐日净值及按袖、按证券的内外成交；独立重建两端股数、现金和净值。第一段新账期末比原账少 40,535.15 元，第二段少 4,569.84 元；两段未解释差额均为零股、零分。各段由空仓现金独立启动。[对账验收](results/F0/bridge_gate.csv) · [第一段日桥](results/F0/bridge/seg1/daily.parquet) · [第二段日桥](results/F0/bridge/seg2/daily.parquet)"
    )
    add("## L1　2,000 万元历史主检验")
    add(
        "两段分别为 2021-01-11 至 2025-03-03（1,001 个交易日、49 个完整月）与 2025-03-03 至 2026-10-12（391 日、18 月）。下表以同月配对的费后收益差计，单位 bp/月。区间按段内连续三月块、10,000 次、种子 4601 计算。删强月列为各段各删最佳三个月后合并的月均差。"
    )
    contrasts = [
        "B-M2",
        "B-A",
        "B-B_lin",
        "B_unfilt-B_lin",
        "B-B_unfilt",
        "B_exit5-B_unfilt",
        "B-B_exit5",
        "M2_liq-M2",
    ]
    rows = []
    for name in contrasts:
        x = cs[(cs.capital == CAP) & (cs.comparison == name)].set_index("stage")
        a = x.loc["all"]
        rows.append(
            [
                name,
                signed(x.loc["seg1", "bp"]),
                signed(x.loc["seg2", "bp"]),
                signed(a.bp),
                f"[{signed(a.lower)}, {signed(a.upper)}]",
                signed(a.drop3),
            ]
        )
    add(table(["比较", "第一段", "第二段", "67 月", "95% 区间", "删强月"], rows))
    add(
        "B 比连续秩融合 B_lin 多 25.50 bp/月，删强月后仍多 5.00 bp；启用门控相对同一选股规则关闭门控的 B_unfilt 多 10.17 bp/月。仅提前退出高非流动性新增股并接力的点估计为 +5.64 bp/月，区间跨零。相对 M2 的第二段落后更大。[分段区间及删月日期](results/comparisons.csv) · [逐月配对](results/paired_months.csv)"
    )
    add(
        "**五项联合门槛。** 四个主账户两段均完整自筹且成交率达标；相对线性融合的改善、风险分散和门控方向三项也均通过。净收益门槛中，B 相对 A 的月差为 +1.23 bp，B 相对 M2 的均值和区间下界均未过线。"
    )
    rows = []
    for arm in ["A", "H5_T10", "B_lin", "B_unfilt", "B_exit5", "B", "M2", "M2_liq"]:
        x = ac[(ac.capital == CAP) & (ac.arm == arm)].set_index("segment")
        q = risk[(risk.capital == CAP) & (risk.arm == arm)].set_index("segment")
        rows.append(
            [
                arm,
                pct(x.loc[1, "net"]),
                pct(x.loc[2, "net"]),
                f"{q.loc['all', 'active_IR']:.3f}",
                pct(q.loc["all", "TE"]),
                pct(q.loc["all", "relative_MDD"]),
                f"{q.loc['1', 'beta']:.3f} / {q.loc['2', 'beta']:.3f}",
            ]
        )
    add(
        table(
            [
                "账户",
                "第一段净收益",
                "第二段净收益",
                "全期主动 IR",
                "年化跟踪误差",
                "两段最深相对回撤",
                "两段 β",
            ],
            rows,
        )
    )
    add(
        "段净收益包含期末开盘清算。主动风险指标使用同日普通收盘和沪深 300 全收益指数，分别取各段最深相对回撤。第二段 B 的 β 高于 A，低于 M2。相对单腿 A、H5 的分散门槛通过，B 和 H5 的 IR 差仍有较大抽样不确定性。[逐段风险](results/risk.csv) · [IR 与跟踪误差的配对区间](results/risk_intervals.csv) · [逐日账户及事前 60 日 β](results/risk_daily.parquet)"
    )
    add("![两段独立的人民币账户曲线](results/equity.png)")
    add(
        "曲线分别从 2,000 万元起步，显示普通收盘；指数在各段首个收盘重定基。完整年度、部分年度和跨段的 2025 年分别列示。[年度费后收益、同日基准超额与最大回撤](results/annual.csv)"
    )
    add("## C1　整手与最低可行规模")
    c1arms = ["A", "B", "B_lin", "M2", "M2_liq"]
    rows = []
    for cap in [2000000, 5000000, 10000000, 20000000]:
        row = [f"{cap // 10000} 万"]
        for arm in c1arms:
            x = ac[(ac.capital == cap) & (ac.arm == arm)].sort_values("segment")
            row.append(" / ".join(map(pct, x.total)))
        rows.append(row)
    add(
        "各格为第一段／第二段全计划成交率。券商逐证券、逐日先轧差，再在原净计划方向上匹配成交。所有账户均有可用估价。"
    )
    add(table(["档位"] + c1arms, rows))
    add(
        "500 万元下，B 两段的可交易计划成交率为 86.70%、86.31%，M2 为 86.24%、86.57%。B 降低了最低佣金触发比例（51.32%、29.68%；M2 为 68.16%、73.14%），但两段全计划成交率都未达到 90%，第二段还低于 M2。两者在本轮四个实测档位中的最低达标本金均为 1,000 万元。EP46 当时测试 200 万、500 万及 2,000 万三档，500 万元原表的 86.32%、86.55% 以原券商计划额为分母。[两种分母的达标档位](results/capacity.csv) · [逐档损耗、费用、持股及现金](results/accounts.csv) · [原口径复算](results/F0/legacy_5m.csv)"
    )
    add("## M1　门控实际改变了哪些持仓")
    s = gate.groupby("reason").sum(numeric_only=True).loc["high"]
    add(
        f"以 B 实际开盘前的全账户状态复制一份，在同一开盘关闭门控。两段共拒绝 {int(s.rejected):,} 个原可入选的高非流动性 Alpha 席位，其中 {int(s.ridge)} 个改由 Ridge 入选，{int(s.net_reduced):,} 个出现实际持股净减，{int(s.no_external):,} 个在 B 当日没有该股的外部订单。这些标记可以重叠。按股票日累计，净减持金额为 {s.reduction_cny / 1e8:.3f} 亿元；Ridge 重选目标金额为 {s.ridge_goal_cny / 1e4:,.2f} 万元。实际决策中因 missing、thin 而失去原有 Alpha 席位均为零。[同态门控对照](results/M1_gate_counts.csv) · [逐证券决策](results/M1_gate_decisions.parquet)"
    )
    add(
        "启用过滤后新增的席位中，1,574 次由下一顺位 Alpha 填入、1,105 次由 Ridge 填入。被拒证券后五日相对共同池的毛收益，两段分别为 −34.60、−36.65 bp。按同一信号日比较新增与被拒集合，后五日毛收益差为 +27.79、+63.47 bp（830、289 个两边均可观察的日期）。价格路径采用可观察的复权开盘，日期等权；每日多席更替按组比较。[替换去向](results/M1_replacement_counts.csv) · [四类席位、自然收益与覆盖](results/M1_windows.csv) · [第一段配对日](results/M1_paired_dates_seg1.csv) · [第二段配对日](results/M1_paired_dates_seg2.csv)"
    )
    add(
        "B 的实仓费后贡献如下，单位万元。旧持仓承担隔夜价格变化，新席位承担开盘后的变化。分红按登记日持有人归属，费用按实际袖分配。每段初始本金 2,000 万元，四类合计逐日核平。"
    )
    rows = []
    for role, name in [
        ("alpha_pure", "纯 Alpha"),
        ("alpha_shared", "双模型共有"),
        ("ridge_added", "门控新增 Ridge"),
        ("ridge_core", "其余 Ridge"),
    ]:
        g = pnl[(pnl.arm == "B") & (pnl.role == role)].set_index("segment")
        rows.append(
            [
                name,
                *[f"{g.loc[k, 'net'] / 1e4:,.2f}" for k in (1, 2)],
                *[f"{g.loc[k, 'fee'] / 1e4:,.2f}" for k in (1, 2)],
            ]
        )
    add(
        table(
            ["席位", "第一段净贡献", "第二段净贡献", "第一段费用", "第二段费用"], rows
        )
    )
    add(
        "纯 Alpha 席位的费后贡献从第一段的负值转为第二段的重要收益来源，常规 Ridge 席位在两段均有正贡献。角色收益也受持仓规模影响。[毛损益、费用、资金占用与段初本金](results/M1_pnl.csv) · [逐日损益](results/M1_daily_pnl.parquet)"
    )
    rc = read("relay_checks")
    add(
        f"半程接力共封存 {rc.sealed_buys.sum():,} 笔买单，实际成交 {rc.filled.sum():,} 笔。成交出现在原建仓后第 6 至第 9 个交易日。逐笔核过卖股预封数量、买款来源、成本上限和主轮换截止日。[接力核验](results/relay_checks.csv)"
    )
    add("## S1　预登记敏感性")
    rows = []
    for n in [
        "S1_low_only-B",
        "S1_adv_two_thirds-B",
        "M2_liq_strict_top10_cash-M2_liq",
    ]:
        row = [n]
        for cap in [5000000, CAP]:
            s = cs[
                (cs.capital == cap) & (cs.stage == "all") & (cs.comparison == n)
            ].iloc[0]
            row.append(f"{signed(s.bp)} [{signed(s.lower)}, {signed(s.upper)}]")
        rows.append(row)
    add(
        table(
            ["比较", "500 万元，bp/月 [95% 区间]", "2,000 万元，bp/月 [95% 区间]"], rows
        )
    )
    add(
        "把门控收紧为最低 Amihud 三分位，收益差的区间跨零；2,000 万元下改用纯成交额倒数筛选，月差为 −5.76 bp。三项均按原登记列作诊断。账户成交按登记的日线开盘、方向和整手规则模拟。税费按分结算；现金分红沿用 EP47 每股实施金额乘登记日袖股数的精度，2,000 万元 B 两段分别有 63、39 条袖级到账额含分以下尾数，核账精度为人民币分。该成交率衡量计划订单的模拟实现程度。两段历史曾用于发现假说，前瞻窗口尚未启动。"
    )
    add("## 复核与交付")
    add(
        "共执行 29 个账户与本金配置，每个配置两段独立回放，共 58 本段账。各账从外部成交、分费、公司行动和逐股库存重建现金、应收及净值，两段月数分别为 49、18。按登记复算和生成报告的入口见运行脚本。[执行入口](run.sh) · [逐项执行记录](results/run_register.csv) · [交付校验](verify.py) · [结果指纹](delivery.sha256)"
    )
    (ROOT / "execution_r2/REPORT.md").write_text("\n\n".join(parts) + "\n")


if __name__ == "__main__":
    run()
