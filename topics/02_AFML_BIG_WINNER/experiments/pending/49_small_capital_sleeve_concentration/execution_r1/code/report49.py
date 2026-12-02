"""Render the standalone Chinese execution report from the validated tables."""

import json
import pandas as pd
from inputs49 import OUT, RUN


def run():
    def read(name):
        return pd.read_csv(OUT / (name + ".csv"))

    def table(header, rows):
        return "\n".join(
            ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
            + ["| " + " | ".join(map(str, row)) + " |" for row in rows]
        )

    def pct(x):
        return f"{x:.2%}"

    def pair(values, formatter=pct):
        return " / ".join(formatter(x) for x in values)

    a = read("accounts")
    risk = read("risk")
    pa = read("paired_statistics")
    au = read("accounting_audit")
    v = json.loads((OUT / "verdicts.json").read_text())

    def mainrows(q):
        return q[
            (q.phase == 0)
            & (q.variant == "base")
            & (
                ((q.capital == 2000000) & (q.arm == "C2_full"))
                | ((q.capital == 5000000) & (q.arm == "C5_full"))
            )
        ]

    def select(cap, arm, variant="base", phase=0):
        return a[
            (a.capital == cap)
            & (a.arm == arm)
            & (a.phase == phase)
            & (a.variant == variant)
        ].sort_values("segment")

    def paired(cap, name):
        return pa[
            (pa.capital == cap) & (pa.comparison == name) & (pa.stage == "all")
        ].iloc[0]

    parts = [
        """# EP49 小本金组合工程实验执行报告

2026-12-02，北京时间。200 万元的 `C2_full` 与 500 万元的 `C5_full` 均未通过历史工程验收。两档都把最低佣金触发率压到了登记上限以内，但前收封单后的全计划成交率仅约 43%，日均现金接近一半。两档均未取得前瞻委托验证提名。[执行前登记](../README.md) · [机器裁决](results/verdicts.json)

## 两档独立裁决

斜线左、右依次为第一段（2021-01-11 至 2025-03-03）和第二段（2025-03-03 至 2026-10-12）。两段各自从空仓和原始本金开始。月差单位为 bp/月，1 bp 为 0.01 个百分点。区间按段内连续三个月分块、10,000 次抽样、种子 4601 计算。"""
    ]
    rows = []
    for x in v:
        cap = x["capital_cny"]
        same = paired(cap, "main-same")
        anchor = paired(cap, "main-20m")
        rows.append(
            [
                f"{cap // 10000} 万 {x['arm']}",
                pair(x["phase_fill_rates"]["0"]),
                pair(min(z) for z in zip(*x["phase_fill_rates"].values())),
                pair(x["mean_cash_segments"]),
                pair(x["min_comm_rates"]),
                f"{x['active_ir_all']:.3f} / {x['ep48_same_tier_active_ir']:.3f}",
                f"{same.bp:+.2f} [{same.lower:+.2f}, {same.upper:+.2f}]",
                f"{anchor.bp:+.2f} [{anchor.lower:+.2f}, {anchor.upper:+.2f}]",
                pair(x["realized_betas"], lambda n: f"{n:.3f}"),
            ]
        )
    parts.append(
        table(
            [
                "本金与主臂",
                "主相位成交率",
                "各段最差相位成交率",
                "日均现金",
                "5 元触发率",
                "全期 IR 主臂 / 同本金父账",
                "对同本金月差 [95% 区间]",
                "对 2,000 万月差 [95% 区间]",
                "实现 β",
            ],
            rows,
        )
    )
    parts.append("""两档均通过第一道资金与股份核验。第二道要求主相位与最差相位逐段均达 90%。第三道中的最低佣金触发率过线，现金超过 10% 上限。第四道的同规模月差与主动 IR 均低于门槛。第五道的机构账月差、区间下界及两段 β 偏差均未过线。200 万对同本金的区间跨零，该档按预登记的均值与 IR 规则裁决。机构参照两段 β 为 0.8531、0.7892。[分段和全期风险指标](results/risk.csv) · [配对统计及逐段删最佳三个月](results/paired_statistics.csv)

## 少袖、替补、封单与回填分别发生了什么

200 万 C2 将原账第一段的平均现金从 27.48% 降至 5.57%，第二段从 27.85% 降至 5.83%。500 万 C5 也把现金降至 6.33% / 7.65%。少袖与每袖席数共同改变，`raw` 对同规模父账的差只能衡量两者的合计作用。下表列出主相位两档的全部十种架构。期间净收益含费用，末日按开盘价格估值；所有成交率均以开盘连续等权净计划额作分母。""")
    arms = [
        "M2_liq",
        "C2_raw",
        "C2_sub",
        "C2_sealed",
        "C2_full",
        "C5_raw",
        "C5_sub",
        "C5_sealed",
        "C5_full",
        "B_conc_full",
    ]
    for cap in [2000000, 5000000]:
        parts.append(f"### {cap // 10000} 万元分段账")
        rows = []
        for arm in arms:
            s = select(cap, arm)
            ir = risk.query(
                "capital==@cap and arm==@arm and phase==0 and variant=='base' and segment==-1"
            ).active_IR.item()
            rows.append(
                [
                    arm,
                    pair(s.fill),
                    pair(s.mean_cash),
                    pair(s.min_rate),
                    pair(s.net),
                    f"{ir:.3f}",
                ]
            )
        parts.append(
            table(
                [
                    "架构",
                    "全计划成交率",
                    "日均现金",
                    "最低佣金触发率",
                    "期间净收益",
                    "合并日主动 IR",
                ],
                rows,
            )
        )
    parts.append("""在各自主规格中，单加可负担性替补后，200 万两段成交率升至 94.64% / 95.13%，500 万升至 94.69% / 94.66%。引入前收基础封单后，两档成交率随即降至约 43%。这一对照同时改变数量冻结时点、限价和买款预留，无法据此把收益差归给其中某一项。历史同开盘日志能区分各步骤的笔数和金额。[逐步骤差额](results/step_differences.csv) · [逐账费用、净收益与成交额](results/accounts.csv)

对 500 万元，`C5_raw` 相对原账的月均净增益为 +32.62 bp，三月块区间 [+10.05, +49.44]，逐段删最佳三个月后仍为 +12.21 bp。200 万元的 `C2_raw` 为 +27.76 bp，区间 [−28.87, +88.30]，删月后为 −26.18 bp。这两项属于消融结果；候选提名只使用预指定 full 臂。""")
    parts.append(
        "![两档资金各工程步骤的成交率与连续账户逐日净值](execution_curves.png)"
    )
    parts.append("""## 逐单解释

对开盘前本袖未持有、本轮入选的席位，以实际获配零股计为轮空。200 万父账第一段开盘价至少 100 元的新席位有 4,875 个，其中 4,490 个成交为零。C2 浓缩后为 87 / 616，加入替补后为 27 / 561，完整封单回填后又升至 360 / 641。父账第一段高价组的最低佣金额外支出为 731.62 元，低价组为 111,809.54 元。额外支出按实付佣金减去同笔成交按万三计提的金额计算。高价席位轮空和低佣磨损发生在不同的订单分布上。[分价格档的逐席与收费统计](results/high_price_seats.csv)

下表金额为该段累计万元。现金预留削减按前收限价计量；外部限价拒单和停牌按当次开盘估值计量；因公司行动撤销的旧券委托按冻结限价计量。各项处于不同的处理阶段，不能直接相加为损失。回填在 full 自身的同一开盘状态上另行结算基础清单；新增计划外金额保留方向，两份真实外部净成交和实付费用均可独立核对。""")
    ex = mainrows(read("execution_constraints"))
    top = mainrows(read("same_state_topup"))
    rows = []
    for z in top.itertuples():
        cons = ex[(ex.capital == z.capital) & (ex.segment == z.segment)].set_index(
            "cause"
        )

        def item(code):
            return f"{cons.at[code, 'security_auctions']:,} / {cons.at[code, 'gross_cny'] / 1e4:,.1f}"

        rows.append(
            [
                z.capital // 10000,
                z.segment,
                item("reserve_buy_trim"),
                item("limit"),
                item("suspension"),
                item("action_cancel"),
                z.changed_auctions,
                f"{z.signed_offplan_delta / 1e4:+.2f}",
                f"{z.full_fee - z.base_fee:+,.2f}",
            ]
        )
    parts.append(
        table(
            [
                "本金（万）",
                "段",
                "预留削买 笔/万元",
                "外部限价 笔/万元",
                "停牌 笔/万元",
                "行动撤单 笔/万元",
                "回填改变外单数",
                "计划外增量（万元）",
                "同状态增费（元）",
            ],
            rows,
        )
    )
    parts.append("""200 万两段实际发生跨腿反向交叉 26 / 9 个证券开盘，交叉 91,036 / 17,267 股。按相同已成交股数单独对两腿计费，反向交叉节约 710.25 / 116.06 元，同向合单再节约 478.24 / 81.99 元。此处仅重算费用；连续账户的 full 减 sealed 还包含库存和后续选股反馈，200 万为 +1.30 bp/月，500 万为 −1.83 bp/月，两者区间均跨零。[跨腿成交与费用](results/cross_leg.csv) · [同状态回填归因](results/same_state_topup.csv) · [完整成交限制](results/execution_constraints.csv)

## 相位稳健性

每档均跑了 C2 的五个及 C5 的两个相位。下表是用于该档裁决的全部原始分段成交率，裁决逐段取最小值。""")
    rows = []
    for x in v:
        phases = x["phase_fill_rates"]
        for ph, (v1, v2) in phases.items():
            rows.append([x["capital_cny"] // 10000, x["arm"], ph, pct(v1), pct(v2)])
        s = pd.DataFrame(phases).T
        for name, vals in [
            ("均值", s.mean()),
            ("最差", s.min()),
            ("最优", s.max()),
            ("极差", s.max() - s.min()),
        ]:
            rows.append(
                [x["capital_cny"] // 10000, x["arm"], name, pct(vals[0]), pct(vals[1])]
            )
    parts.append(
        table(["本金（万）", "主臂", "相位 / 统计量", "第一段", "第二段"], rows)
    )
    parts.append(
        "两档本金下另一架构的原始相位同列在账户总表。六项指标均有相位均值、最差、最优、极差及取得极值的相位编号。[逐相位账户](results/accounts.csv) · [全相位统计](results/phase_summary.csv)"
    )
    parts.append("""## S1 费率、单票上限与跨断点连续账

实付费率为全部佣金、过户费和印花税除以双边外部成交金额。替补率为不可负担而跳过的候选次数占“跳过次数加实际入选的新席位数”的比例。跟踪误差为日主动收益标准差年化。表内对比均使用相位 0。""")
    rows = []
    for cap, arm in [(2000000, "C2_full"), (5000000, "C5_full")]:
        for variant in ["base", "tariff", "cap15", "cap25"]:
            s = select(cap, arm, variant)
            label = {
                "base": "万三，2/K",
                "tariff": "万一点二，2/K",
                "cap15": "万三，1.5/K",
                "cap25": "万三，2.5/K",
            }[variant]
            delta = (
                "—"
                if variant == "base"
                else f"{paired(cap, arm + '_' + variant + '-base').bp:+.2f}"
            )
            rows.append(
                [
                    cap // 10000,
                    label,
                    pair(s.fee_bp, lambda x: f"{x:.2f}"),
                    pair(s.sub_rate),
                    pair(s.TE),
                    delta,
                ]
            )
    parts.append(
        table(
            [
                "本金（万）",
                "费表与上限",
                "实付费率（bp）",
                "高价替补率",
                "年化跟踪误差",
                "对标准主账月差（bp）",
            ],
            rows,
        )
    )
    parts.append("""父账及两种 full 架构在两档本金下都重跑了万一点二费表。主账降佣后实付费率下降，两档主账的成交率仍约为 43%。[全部费率与单票上限敏感性](results/step_differences.csv)

两本主相位自然漂移账和两本 65%–75% 带宽账各有 1,391 行。整段只投入一次本金，2025-03-03 继续沿用原袖序、到期日、已封委托与资产。自然漂移账在 2025-02-28 / 03-03 的实际持股数量分别为 151,000 / 128,600 股（200 万）和 392,300 / 381,700 股（500 万）。3 月 17 日换股先撤失效委托，再核算继承证券的可估库存。带宽账只在轮换时解锁既有待投入款，从已结算且未被订单预留的现金调拨。""")
    rows = []
    for cap, arm in [(2000000, "C2_full"), (5000000, "C5_full")]:
        for variant in ["drift", "band"]:
            z = select(cap, arm, variant).iloc[0]
            rows.append(
                [
                    cap // 10000,
                    variant,
                    f"{z.end_nav:,.2f}",
                    pct(z.net),
                    pct(z.mean_cash),
                    pct(z.fill),
                    f"{z.active_IR:.3f}",
                    f"{z.end_stock:,.2f}",
                ]
            )
    parts.append(
        table(
            [
                "本金（万）",
                "连续账",
                "期末净值（元）",
                "净收益",
                "日均现金",
                "成交率",
                "主动 IR",
                "期末持股估值（元）",
            ],
            rows,
        )
    )
    parts.append("""带宽相对漂移的 68 个完整月净差分别为 +1.22 和 +0.16 bp/月。末日未成交的卖单按登记撤销，留下的可估库存计入末日开盘净值。因此期末净值含上表的持股估值。分段 IR 按首个普通收盘对齐、排除末日开盘；合并两段日主动收益计算全期 IR。[断点与期末快照](results/continuous_bridge.csv) · [分年费后收益、同窗基准超额及回撤](results/annual.csv) · [逐月配对收益](results/paired_months.csv)

## 复核和重放

F0 核验 28 项登记指纹。原始输入含 1,389 个信号日、407,372 个股票日；163 个信号日的 Ridge 席数偏离 29。六本父账独立重放通过注册的日账及逐券净单核验。其余 88 本分段、相位及连续账由成交、公司行动和库存独立重建；最大未解释股份差为 0，各项资金核验差均小于半分。两档均完成 49 + 18 个完整月统计。全程使用冻结的 Ridge、H5 分数和精确流动性门控，未重训。""")
    parts.append(
        f"88 本账最大逐袖或整户现金误差 {au.cash_error.max():.2e} 元，最大股票市值误差 {au.stock_error.max():.2e} 元。原始成交清单、分袖配额、前收意向、限价、快照、预留现金、逐日库存及到期日见账户目录。券商排队、开盘撮合的实际可得量与实盘滑点仍需前瞻数据。[独立核账](results/accounting_audit.csv) · [逐账户账本](results/arms/) · [六本父账](results/books/M2_liq/) · [输入收据](results/execution_inputs.csv) · [交付指纹](delivery.sha256)"
    )
    parts.append("""在实验目录使用项目 Python 3.11 环境依次执行下列命令。`baseline.py` 与 `run49.py` 会重新生成本执行版账本。原登记清单指向的 README 和父账仍保留各自的封存指纹。

```bash
python code/verify_registration.py
python -m pytest -q tests
python execution_r1/code/baseline.py
python code/verify_registration.py --replay-results execution_r1/results
python execution_r1/code/run49.py
python execution_r1/code/validate49.py
python execution_r1/code/evaluate49.py
python execution_r1/code/diagnostics49.py
python execution_r1/code/figure49.py
python execution_r1/code/report49.py
(cd execution_r1 && sha256sum --check --quiet delivery.sha256)
```""")
    (RUN / "REPORT.md").write_text("\n\n".join(parts) + "\n", encoding="utf-8")


if __name__ == "__main__":
    run()
