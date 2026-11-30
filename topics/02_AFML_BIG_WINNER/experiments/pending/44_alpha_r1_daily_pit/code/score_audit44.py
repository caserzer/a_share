"""Recompute forecasting diagnostics from saved stock-level scores, without filtering picks on labels."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
OUTPUT = ROOT/'outputs/score_quality'
ARMS = ['state','rolling','static','random','fixed_all','full']
SPANS = {
    '300': [('2021-01-11','2025-03-03'),('2025-03-03','2026-10-12')],
    '800': [('2021-01-11','2023-06-15'),('2023-06-19','2025-03-03'),('2025-03-03','2026-10-12')]
}

def by_day(scores, arms=ARMS):
    label = 'h_label'
    # Instrument descending is the original account's tie breaker.
    scores = scores.sort_values(['signal_date','instrument'], ascending=[True,False])
    day = scores.signal_date
    count = day.map(day.value_counts())
    group = scores.groupby('signal_date',sort=False)
    re = group[label].rank(method='average',pct=True)
    # Realized deciles follow the upstream ascending return / ascending symbol
    # ordinal convention. Ranks for IC still give ties their average rank.
    by_symbol = scores.sort_values(['signal_date','instrument'])
    ordinal = by_symbol.groupby('signal_date')[label].rank(method='first').reindex(scores.index) - 1
    n_realized = group[label].transform('count')
    deciles = 1 + np.floor(10*ordinal/n_realized.where(n_realized>0))
    results=[]
    for arm in arms:
        if arm not in scores:
            continue
        rank_all = group[arm].rank(ascending=False,method='first')
        top = rank_all <= count//10
        # Spearman ranks are both computed on the paired, realized cross-section.
        rank = scores[arm].where(scores[label].notna()).groupby(day).rank()
        a = rank-rank.groupby(day).transform('mean')
        b = re-re.groupby(day).transform('mean')
        numerator=(a*b).groupby(day).sum()
        denom=np.sqrt((a*a).groupby(day).sum() * (b*b).groupby(day).sum())
        z=pd.DataFrame(dict(rank_ic=numerator/denom.where(denom>0), universe=group.size(),
                            labelled=group[label].count(), d10_selected=top.groupby(day).sum(),
                            d10_labelled=(top & re.notna()).groupby(day).sum(),
                            entry_idx=group.entry_idx.first()))
        for n in range(1,11):
            z[f'd{n}_count']=(top & deciles.eq(n)).groupby(day).sum()
        assert np.array_equal(z[[f'd{n}_count' for n in range(1,11)]].sum(axis=1),z.d10_labelled)
        results.append(z.reset_index().assign(arm=arm))
    return pd.concat(results,ignore_index=True)


def run(family,h,pool):
    src=ROOT/f'outputs/signals/{family}/h{h}/{pool}.parquet'
    scores=pd.read_parquet(src)
    label='h_label'
    assert scores[label].isna().any()
    assert not scores.duplicated(['signal_date','instrument']).any()
    assert np.isfinite(scores[[a for a in ARMS if a in scores]].to_numpy()).all()
    daily=by_day(scores)
    calendar=pd.read_parquet(next(ROOT.parent.glob('36_*/private/market.parquet'))).index
    idx=daily.entry_idx.to_numpy()
    assert np.array_equal(daily.signal_date.to_numpy(), calendar[idx-1].to_numpy())
    daily['entry_date']=calendar[idx]
    daily['maturity']=calendar.to_series().reset_index(drop=True).reindex(idx+h).to_numpy()
    check=pd.read_parquet(src.parent/f'daily_diagnostics_{pool}.parquet')
    paired=daily.merge(check,on=['signal_date','arm'],validate='1:1')
    np.testing.assert_allclose(paired.rank_ic,paired.rankic,atol=1e-11,equal_nan=True)
    for field,other in [('d10_selected','selected_d10'),('d10_labelled','labelled_d10')]:
        assert np.array_equal(paired[field],paired[other])
    assert np.array_equal(paired[[f'd{k}_count' for k in range(1,6)]].sum(axis=1),paired.in_d1_d5)
    tag=dict(family=family,signal_h=h,pool=pool)
    dest=OUTPUT/family/f'h{h}';dest.mkdir(parents=True,exist_ok=True)
    daily.assign(**tag).to_parquet(dest/f'{pool}_daily.parquet',index=False)
    items=[]
    for i,(s,e) in enumerate(SPANS['300' if pool=='300' else '800'],1):
        # A forecast belongs to a segment only when entry and maturity both fit
        # in it. Retain all individual score days in the daily artifact as well.
        part=daily[(daily.entry_date>=s)&(daily.maturity<=e)]
        for arm,group in part.groupby('arm'):
            for year,g in [('all',group),*group.groupby(group.entry_date.dt.year)]:
                n=g.d10_labelled.sum()
                rec=dict(tag,segment=i,arm=arm,year=year,signal_days=len(g),
                         first_signal=g.signal_date.min(),last_signal=g.signal_date.max(),
                         rankic_days=g.rank_ic.count(),mean_rankic=g.rank_ic.mean(),
                         eligible_rows=g.universe.sum(),labelled_rows=g.labelled.sum(),
                         d10_selected=g.d10_selected.sum(),d10_labelled=n,
                         d10_unlabelled=g.d10_selected.sum()-n)
                rec.update({f'd{k}_fraction':g[f'd{k}_count'].sum()/n if n else np.nan for k in range(1,11)})
                rec['d1_d5_fraction']=sum(rec[f'd{k}_fraction'] for k in range(1,6))
                items.append(rec)
    pd.DataFrame(items).to_csv(dest/f'{pool}_summary.csv',index=False)

if __name__=='__main__':
    p=argparse.ArgumentParser()
    p.add_argument('family')
    p.add_argument('h',type=int)
    p.add_argument('pool')
    args=p.parse_args()
    run(args.family,args.h,args.pool)
