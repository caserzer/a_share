"""Publish the registered rows in design order, without performance-based selection."""
from pathlib import Path
import json

import matplotlib
matplotlib.use("Agg")
import matplotlib.pyplot as plt
import numpy as np
import pandas as pd
import yaml

import runtime52 as rt


def pct(v):
    return f"{100*v:.2f}%"


def chart(daily,code_groups,dest):
    figure,axes=plt.subplots(len(code_groups),2,figsize=(12.4,2.8*len(code_groups)),sharex=True,sharey="row")
    for row,(group,codes) in enumerate(code_groups):
        for phase in (0,1):
            ax=axes[row,phase]
            for code in codes:
                d=daily[(daily.phase==phase)&(daily.arm==code)].set_index("date").nav
                if row==0:
                    ax.plot(d.index,d/rt.CAP,label=code,linewidth=1.15)
                else:
                    ax.plot(d.index,(d/d.cummax().clip(lower=rt.CAP)-1)*100,label=code,linewidth=1.1)
            ax.set_title(f"{group}  |  Phase {phase}",fontsize=10,loc="left")
            ax.grid(alpha=.18)
            ax.set_ylabel("NAV / initial" if row==0 else "Drawdown (%)")
            ax.legend(ncol=len(codes),loc="lower left",fontsize=7,frameon=False)
    figure.tight_layout()
    figure.savefig(dest,dpi=150)
    plt.close(figure)


def main():
    root=rt.OUT
    extra=yaml.safe_load((rt.ROOT/"parking.yaml").read_text())["arms"]
    named=rt.CONFIG["arms"] | extra
    metrics=pd.read_csv(root/"account_metrics.csv").set_index(["phase","arm"])
    audit=pd.read_csv(root/"independent_checks.csv").set_index(["phase","arm"])
    complete=json.loads((root/"completion.json").read_text())
    daily=pd.read_parquet(root/"daily_accounts.parquet")
    daily["date"]=pd.to_datetime(daily.date)
    funds=[]
    for p in (0,1):
        for n in [k for k in named if k.startswith(("F","P"))]:
            folder=rt.folder(n,p)
            t=pd.read_parquet(folder/"treasury.parquet")
            orders=folder/"treasury_orders.parquet"
            traded=pd.read_parquet(orders) if orders.exists() else None
            funds.append(dict(phase=p,arm=n,equity_to_reserve_CNY=t.to_fund_cents.clip(lower=0).sum()/100,
                reserve_to_equity_CNY=-t.to_fund_cents.clip(upper=0).sum()/100,transfer_days=t.to_fund_cents.ne(0).sum(),
                fund_fill_count=int(t.trades.sum()),cash_dividends_CNY=t.paid_cents.sum()/100,ETF_fees_CNY=t.fee_cents.sum()/100,
                volume_limited_orders=int((traded.requested>traded.filled).sum()) if traded is not None else 0))
    pd.DataFrame(funds).to_csv(root/"treasury_summary.csv",index=False)
    responses=pd.read_parquet(root/"exposure_response.parquet")
    responses.groupby(["phase","arm","sessions"]).agg(decisions=("change","size"),
        average_stock_change=("change","mean"),median_stock_change=("change","median")).reset_index().to_csv(root/"exposure_response_summary.csv",index=False)
    figures=rt.ROOT/"execution_r1/figures"
    figures.mkdir(exist_ok=True)
    chart(daily,[("Account NAV",["C00","C02","V13","VT","W12"]),
                 ("Stock exposure controls",["C00","C02","V13","VT","W12"]),
                 ("Selection and timing",["C00","S01","G01","G03","J01"]),
                 ("Initial reserve",["C04","F01","F02","F04","F05"]),
                 ("Dynamic reserve",list(extra))],figures/"account_paths.png")
    header=["# EP52 执行结果　500 万元现货账户的回撤控制",
        "2026-12-03，北京时间。主登记覆盖 51 个具名规则及 61 档固定股票市值上限，两个相位合计 224 本。补充登记的 4 种动态储备用途另计 8 本。232 本均已按各自登记完成历史回放。下表按登记顺序列账户。费后收益已扣模拟实付费用。MDD 使用各账户自己的高点与低点，正数表示跌幅。[主登记](../README.md) · [主登记指纹](../registration.sha256) · [动态储备补充登记](../PARKING_REGISTRATION.md) · [补充指纹](../parking-registration.sha256)",
        "普通估值共 1,390 次，另有起点 2021-01-11 的 500 万元和终点 2026-10-12 的开盘估值。全期年化按实际相隔日数除以 365.25，第二段取 2025-03-03 至 2026-10-09 的普通收盘。日均股票仓位取普通收盘实持股票市值除以同日整户净值。基金市值单列。固定留现 C04/C05 分别隔离起始本金的 20% 和 30%，此后比例随净值变化。表中每对数字依次为相位 0、相位 1。[全部 232 本指标，含 Calmar、主动 IR、费用和成交](results/account_metrics.csv) · [完整年度净收益、全收益指数与超额](results/annual.csv) · [净值与回撤图](figures/account_paths.png)"]
    lines=header.copy()
    groups=[("账户参照","C"),("波动率与减席","V"),("两腿风险预算","A"),("净值水线、底仓与恢复","W"),
            ("市场与组合风险","B"),("排期、集中度和选股","S"),("否决、行业和组合","GJ"),
            ("初始防守储备与带宽","F"),("动态减仓资金的去向","P")]
    for title,codes in groups:
        lines.extend(["## "+title,"| 账户 | 规则 | 全期费后累计收益 | 费后年化 | 全期 MDD | 第二段 MDD | 日均股票仓位 |\n|---|---|---:|---:|---:|---:|---:|"])
        for n,cfg in named.items():
            if n[0] not in codes:
                continue
            pair=lambda col:" / ".join(pct(metrics.at[(p,n),col]) for p in (0,1))
            lines[-1]+="\n| "+" | ".join([n,cfg["label"]]+[pair(c) for c in ("net","cagr","full_mdd","seg2_mdd","full_mean_stock")])+" |"
    m=pd.read_csv(root/"exposure_matched.csv")
    missing=m[~m.within_half_pp]
    names="、".join(missing.arm.unique())
    cov=audit.prior_sector_coverage.dropna()
    lines.extend(["## 对照、执行与数据覆盖",
        f"每个具名规则在两相位、全期及两历史段分别与固定市值上限账户匹配实际股票均仓，共 {len(m)} 项。{len(m)-len(missing)} 项相差不超过 0.5 个百分点，余下 {len(missing)} 项涉及 {names}。固定上限按 1 个百分点离散，同一总目标执行后的实际仓位会因收盘取整、到期排期、旧持仓和卖出能力而变动。匹配用到了整段真实仓位，作为事后归因。配对费后月差以 68 个完整月、三月连续块、10,000 次抽样按同相位计算。[匹配明细](results/exposure_matched.csv) · [配对差及区间](results/paired.csv) · [逐月差](results/monthly_paired.csv.gz)",
        "全期最深三次互不重叠的水下区间分别列峰谷、恢复日期和持续时间，未恢复以空值和观察截止日期区分。最强十个指数反弹日与 EP45 的三个指定日期合并保留标志。风险预算每次降低后按第 1、5、10 个交易日的实际仓位与触发前收盘比较。资金隔离、无动态目标的账在目标栏留空。[各账峰谷与截止日](results/drawdowns.csv) · [三次水下区间](results/deepest_three.csv) · [反弹日](results/rebounds.csv) · [仓位响应汇总](results/exposure_response_summary.csv) · [逐次响应](results/exposure_response.parquet)",
        f"行业相关的 14 本账按估值日持股金额核算，前收行业标签覆盖 {pct(cov.min())} 至 {pct(cov.max())}。使用申万二级历史区间，含未知桶，属于 Historical-proxy。S08 仅覆盖已取得发行人原件的一月解禁日历，两相位实际从原名单移除 {int(audit.at[(0,'S08'),'removed_seats'])}、{int(audit.at[(1,'S08'),'removed_seats'])} 次。其余月份和未覆盖事件维持原规则。S06 使用成熟队列的复权收益估计选股机会，实际账户仍按逐笔模拟费用结算。[资金与选股核对](results/independent_checks.csv) · [一月公告原始清单](../../38_csi300_weekly_monthly_alpha_discovery/rounds/95_announced_unlock/results/documents.csv)",
        "基金行情每只覆盖 1,392 个交易日，含回放开始前的 2021-01-08。五年国债 ETF 的五次样本内因子变化已同五次份额分红日期与金额核对，同一分红重复记录按登记、除息、派付日及每份金额去重。黄金、短融 ETF 在该区间的因子均保持不变。固定储备比较用 C04，防守仓带宽另有 F07 零息对照，动态转款比较用 P00。不同投资工具会改变全户净值、可用现金、次日可转款和后续股票持仓，各臂净收益差包括这些变化。成交按日线收盘代理，全日成交量仅给出外部成交上限，真实尾盘排队及滑点缺逐笔证据。历史样本已在前序研究中观察，登记后前瞻样本未计入。[ETF 原始接口回执](../sources/etf/receipts.json) · [行情覆盖](results/etf_coverage.csv) · [逐账划款、分红和费用](results/treasury_summary.csv)",
        "## 核验与复现",
        f"主登记签署时校验了 1,528 项父输入。八本 EP51 基准账的资金、逐袖持股及相关流水逐表一致。全部 232 本又从成交、公司行动和划款重建股数与资金，核验 {complete['audited_file_refs']:,} 份分账文件，最大股数误差为零，最大金额误差 {complete['max_CNY_error']:.3g} 元。初次构建行业面板时，代码对无退出日的开放区间报错。修复后才开始相关账户回放，原日志和重跑日志保留。[独立核验结果](results/completion.json) · [每日整户与双腿资金](results/daily_accounts.parquet) · [分账成交和持仓](results/books/) · [复现方法](REPRODUCE.md) · [交付指纹](delivery.sha256)"])
    (rt.ROOT/"execution_r1/REPORT.md").write_text("\n\n".join(lines)+"\n")


if __name__=="__main__":
    main()
