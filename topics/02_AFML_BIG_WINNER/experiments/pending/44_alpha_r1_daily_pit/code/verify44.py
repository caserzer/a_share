"""Audit the execution grid, source clocks, primary inference, and saved results."""
import argparse
import hashlib
import json
import re
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import numpy as np
import pandas as pd
import pyarrow.parquet as pq

from paired44 import ROOT, SUMMARY, OUT, CONFIG, PRIMARY, stats

def sha(p):
    with p.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def verify_stat():
    dst=ROOT/'outputs'
    assert sha(ROOT/'REGISTRATION.md')==CONFIG['registration_sha256']
    assert sha(next(ROOT.glob('*.pdf')))==CONFIG['paper_sha256']
    masks=0
    label_checks=0
    poses={}
    rng=np.random.default_rng(4401)
    d300=next(ROOT.parent.glob('36_*/private'))
    wide=Path.home()/'.cache/a_share/ep38_three_track/market'
    for family in ('r78','alpha101'):
        for h in (5,10):
            where=dst/'signals'/family/f'h{h}'
            m=pd.read_parquet(where/'masks.parquet')
            fold=pd.read_csv(where/'training_folds.csv',parse_dates=['start','max_maturity'])
            assert fold.max_maturity.lt(fold.start).all()
            assert m.mature_through.le(m.signal_date).all() and m.history_count.le(60).all()
            assert (m.history_count==60).all() and (m.neighbors.map(len)==30).all()
            assert not m.fallback.fillna('').ne('').any()
            assert len(fold)==24 and len(m)==1391
            masks+=len(m)
            for pool in ('300','800','800ex300'):
                t=pd.read_parquet(where/f'{pool}.parquet',columns=['signal_date','instrument','entry_idx','h_label','maturity'])
                assert not t.duplicated(['signal_date','instrument']).any()
                dates=pd.read_csv(SUMMARY/f'calendar_{pool}.csv',parse_dates=['date']).date
                assert np.array_equal(dates.iloc[t.entry_idx-1].to_numpy(),t.signal_date.to_numpy())
                if pool=='800':
                    sub=t.loc[:,['signal_date','instrument']].merge(m300.rename('m300'),left_on=['signal_date','instrument'],right_index=True,how='left')
                    poses[family,h]=sub.loc[sub.m300.ne(True),['signal_date','instrument']].reset_index(drop=True)
                if pool=='300':
                    member=pd.read_parquet(d300/'daily_members.parquet')
                    m300=member.rename_axis(index='signal_date',columns='instrument').stack()
                if pool=='800ex300':
                    pd.testing.assert_frame_equal(t[['signal_date','instrument']],poses[family,h],check_dtype=False)
                sample=t.iloc[rng.choice(len(t),min(8000,len(t)),replace=False)].copy()
                op=pd.read_parquet((d300 if pool=='300' else wide)/'qfq_open.parquet').loc[:CONFIG['historical_endpoint']]
                i=sample.entry_idx.to_numpy()
                j=op.columns.get_indexer(sample.instrument)
                assert j.min()>=0
                ok=i+h<len(op)
                label=np.full(len(i),np.nan)
                label[ok]=op.to_numpy()[i[ok]+h,j[ok]]/op.to_numpy()[i[ok],j[ok]]-1
                np.testing.assert_allclose(label,sample.h_label,equal_nan=True)
                label_checks+=len(i)
    ledger=pd.read_csv(SUMMARY/'segments.csv',dtype={'pool':str})
    assert len(ledger)==1780 and ledger.ledger_error.max()<1e-8
    keys=['family','pool','signal_h','hold','seats','arm','fee_scheme']
    assert not ledger.duplicated(keys+['segment']).any()
    missing=ledger[ledger.first_missing_valuation.notna()]
    assert missing.missing_instrument.notna().all()
    expected=[]
    for family in ('r78','alpha101'):
        for pool in ('300','800','800ex300'):
            for h,hold in ((5,5),(10,5),(10,10)):
                for seats in (['Top10','Pool'] if h==5 else ['Top10','D10','Pool']):
                    arms=['equal'] if seats=='Pool' else ['static','rolling','random','state','fixed_all','full']
                    for arm in arms:
                        for fee in (['zero','double','project','paper'] if h==5 else ['zero','double','project']):
                            n=2 if pool=='300' else 3
                            ss=list(range(1,n+1))+([2025] if h==5 and family=='alpha101' else [])
                            for seg in ss:
                                expected.append((family,pool,h,hold,seats,arm,fee,seg))
    assert set(ledger[keys+['segment']].itertuples(index=False,name=None))==set(expected)
    for row in ledger.itertuples(index=False):
        dir_=dst/'accounts'/row.family/row.pool/f'h{row.signal_h}'/f'H{row.hold}'/row.seats/row.arm/row.fee_scheme
        assert pq.read_metadata(dir_/f'daily_{row.segment}.parquet').num_rows==row.days
        assert pq.read_metadata(dir_/f'trades_{row.segment}.parquet').num_rows==row.trade_rows
    hist=pd.concat(pd.read_csv(x) for x in sorted(SUMMARY.glob('ep43_parity_*.csv')))
    assert hist.max_abs_error.max()==0 and len(hist)==45
    base=dst/'accounts/r78/300/h10/H10/D10'
    reconstructed=[]
    days=pd.read_csv(SUMMARY/'calendar_300.csv',parse_dates=['date']).set_index('date')
    end_of_month=days.groupby(days.index.to_period('M')).apply(lambda f:f.index[-1]).to_dict()
    for seg in (1,2):
        ns=pd.concat([pd.read_parquet(base/arm/'project'/f'daily_{seg}.parquet').nav.rename(arm)
                      for arm in ['state','rolling']],axis=1,join='inner')
        for dt in ns.index.to_period('M').unique():
            lo,hi=end_of_month.get(dt-1),end_of_month[dt]
            if lo in ns.index and hi in ns.index:
                ret=ns.loc[hi]/ns.loc[lo]-1
                reconstructed.append((seg,str(dt),(ret['state']-ret['rolling'])*10000))
    pairs=pd.DataFrame(reconstructed,columns=['segment','month','diff_bp'])
    primary=pd.read_csv(OUT/'primary.csv',dtype={'segment':str})
    assert len(pairs)==67
    for seg,rows in [('all',pairs),*pairs.groupby('segment')]:
        computed=stats(rows,True)
        obs=primary.loc[primary.segment.eq(str(seg))].iloc[0]
        for col in ['months','net_bp','best3_removed_bp','lo_bp','hi_bp']:
            np.testing.assert_allclose(computed[col],obs[col],rtol=1e-10,atol=1e-10)
    return dict(frozen_feature_families=2,score_panels=12,mask_date_records=masks,raw_label_sample_checks=label_checks,
                account_specs=len(ledger[keys].drop_duplicates()),segment_accounts=len(ledger),
                annual_2025_reset_books=int(ledger.segment.eq(2025).sum()),early_stops=len(missing),
                trade_rows=int(ledger.trade_rows.sum()),account_days=int(ledger.days.sum()),
                max_ledger_error=ledger.ledger_error.max(),original_account_parity_rows=len(hist),
                max_prior_book_error=0,independently_reconstructed_primary_months=len(pairs),forward_days=0)

def main():
    p=argparse.ArgumentParser()
    p.add_argument('--seal',action='store_true')
    args=p.parse_args()
    rec={'statistical_replay':verify_stat()}
    if args.seal:
        from author_integrity44 import verify_author
        rec['frozen_author_replay']=verify_author()
        register=pd.read_csv(ROOT/'run_register.csv')
        assert register.item.is_unique and not register.status.isin(['RUNNING','NOT_RUN']).any()
        assert all((ROOT/source).exists() for source in register.evidence)
        for doc in ROOT.rglob('*.md'):
            for ref in re.findall(r'\]\(([^ )]+)\)',doc.read_text()):
                if ref.startswith(('https://','http://','#')):
                    continue
                assert ref=='artifact_hashes.csv' or (doc.parent/ref.split('#')[0]).exists(), (doc.name,ref)
        records=sorted(f for f in ROOT.rglob('*') if f.is_file() and '__pycache__' not in f.parts
                       and f.name not in ('artifact_hashes.csv','verification.json.tmp') and f!=ROOT/'verification.json')
        def describe(f):
            return (str(f.relative_to(ROOT)),f.stat().st_size,sha(f))
        with ThreadPoolExecutor(max_workers=4) as pool:
            rows=list(pool.map(describe,records))
        manifest=ROOT/'artifact_hashes.csv'
        pd.DataFrame(rows,columns=['path','bytes','sha256']).to_csv(manifest,index=False)
        rec['manifest']=dict(files=len(rows),bytes=sum(x[1] for x in rows),sha256=sha(manifest))
    print(json.dumps(rec,indent=2))
    (ROOT/'verification.json').write_text(json.dumps(rec,indent=2)+'\n')

if __name__=='__main__':
    main()
