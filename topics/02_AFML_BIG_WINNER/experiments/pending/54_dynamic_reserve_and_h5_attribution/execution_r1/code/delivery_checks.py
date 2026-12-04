"""Assemble provenance, close-date claim checks and a receipt joining the supplemented market to every completed book."""
from extended_market import *
from measure54 import inventory
def main():
    new,_=inventory();cohort=json.loads((RUN/"seals/history_A.json").read_text())
    rows=[]
    for n in ["P_LEG","P_SLEEVE",*new]:
        for ph in (0,1):
            a=read(n,ph,"parking_assignments");p=read(n,ph,"parking_payments");b=read(n,ph,"parking_balances").set_index("i")
            req=read(n,ph,"parking_requests")
            assert (p.paid_session>=p.assigned_session).all()
            for cut in CUTS:
                assigned=a[a.assigned_session<=cut].groupby("request_id").cents.sum()
                paid=p[p.paid_session<=cut].groupby("request_id").cents.sum()
                left=assigned.sub(paid,fill_value=0)
                assert (left>=0).all() and left.sum()==b.at[cut,"locked"]
                rows.append(dict(arm=n,phase=ph,date=DAYS[cut],assigned_cents=int(assigned.sum()),paid_cents=int(paid.sum()),
                                 locked_cents=int(left.sum()),unpaid_requests=int(left.gt(0).sum())))
    csv("request_cutoff_checks",rows)
    coverage=[]
    def item(dataset,first,last,status,extent,source,time):
        coverage.append(dict(dataset=dataset,first=first,last=last,status=status,extent=extent,source=source,availability=time))
    item("历史主窗口","2021-01-11","2026-10-12 09:30","SIGNED_HISTORY","1390 closes and one open; previously observable valuations","seals/history_A.json","upstream immutable deliveries, known before extension")
    item("九月共同池","2026-09-01","2026-09-30","PASS","21 dates, 6217 daily security keys and two eligibility flags","results/september_parity.json","reconstructed on the registration date using the archived September folds")
    item("日历、股票原始行情与成交量、涨跌停及停牌","2026-10-09","2026-12-04","OBSERVED","41 market-wide partitions per price, limit and suspension API","extension_inputs/market/checks.json","retrieved after prior trading sessions; timestamp per response")
    item("原口径成分、股票日线及复权因子","2026-10-09",SIGNAL,"OBSERVED","301 securities across observed weekly membership vintages","seals/feature_inputs.json","November vintages also present in EP46; 79 interrupted bar requests recovered")
    item("股票除权、分红和配股","2026-10-09","2026-12-04","VERIFIED",f'{len(pd.read_parquet(EXT/"implemented_actions.parquet"))} validated ordinary entitlement rows in native symbol universe; rights checked through Dec 4',"extension_inputs/market/corporate_check.json","provider snapshots from registration date with dated implementation notices")
    item("证券吸收合并","2026-10-16","2026-10-29","VERIFIED","dated conversion and listing terms for two predecessors; reconciliation for every account","extension/merger_sources/notices.json","issuer notices Oct 13 and Oct 27, archived on Dec 4")
    item("共同池冻结排名及资格","2026-10-08",SIGNAL,"VERIFIED","12147 securities x signal-date rows; frozen Q3 Ridge A, Q4 H5","extension/ranking_coverage.csv","historical reconstruction; H5 state ICs enter only after label maturity")
    item("十袖动态 ETF","2026-10-09","2026-12-04","VERIFIED","511010.SH and 511360.SH actual open, close, volume, adjustment and dated distributions","extension_inputs/coverage.json","vendor historical response through Dec 4")
    item("沪深300全收益估值","2026-10-08","2026-12-04","CLOSE_ONLY","official CSI close through Dec 4; Oct 12 terminal open unavailable in both providers","benchmark_sources/checks.json","signal series through Dec 3 sufficient for Dec 4; official Dec 4 close used only for evaluation")
    item("历史延伸","2026-10-13","2026-12-04","RECONCILED","40 accounts, 39 full sessions, Oct 12 transition separate","extension/account_metrics.csv","public historical data including prior EP46 work, collected after the sessions")
    item("两条前瞻轨","2026-12-07",None,"FORWARD_PENDING","24 streams, 12 verified continuous inventories, 0 paired contemporaneous receipts","forward/streams.csv","first eligible trading day strictly after registration")
    csv("input_coverage",coverage)
    # Match full-period Calmar to the actual inception open. Segment returns retain their prior close anchors.
    periods=pd.read_csv(OUT/"segments.csv")
    measured=pd.read_csv(OUT/"account_metrics.csv").set_index(["arm","phase"])
    full=periods.window=="full"
    periods.loc[full,"calmar"]=[measured.at[(row.arm,row.phase),"calmar"] for row in periods[full].itertuples()]
    periods["index_status"]=np.where(periods.benchmark.notna(),"OBSERVED","INDEX_OPEN_UNAVAILABLE")
    csv("period_metrics",periods)
    support=["D2_full_baskets.parquet","D2_full_groups.csv","D2_segment_groups.csv","D2_coverage.csv","D2_multi_distribution_check.csv","D5_donor_sizes.csv","request_cutoff_checks.csv","fund_stock_opportunities.csv","benchmark_matched_clocks.csv","period_metrics.csv"]
    assert all((OUT/k).exists() for k in support)
    jsonout(RUN/"seals/history_supplement.json",dict(original=digest(RUN/"seals/history_A.json"),registered_decisions="unchanged",
            scope="whole-window D2 and multiple dated payouts, D5 donor-size summary, cutoff checks, ETF opportunity and same-clock index measurements",
            files={k:digest(OUT/k) for k in support}))
    receipts={f"p{ph}/{n}":digest(EXT/"books"/f"p{ph}"/n/"receipt.json") for ph in (0,1) for n in cohort["selected"]}
    jsonout(RUN/"seals/extension_delivery.json",dict(status="RECONCILED",history_A=digest(RUN/"seals/history_A.json"),held_fixed=digest(RUN/"seals/extension_unblinding.json"),
            projection=digest(RUN/"seals/merger_projection.json"),receipts=receipts,periods=["2026-10-12 open to close","2026-10-13 through 2026-12-04 close"],
            metric_file=digest(EXT/"account_metrics.csv"),forward=digest(RUN/"forward/streams.csv")))
if __name__=="__main__":main()
