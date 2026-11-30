"""Independently bind all author responses, stock scores, and matched annual accounts."""
from collections import Counter
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT=Path(__file__).resolve().parents[1]
BASE=ROOT/'outputs/signals/author/h5'
ACCOUNT=ROOT/'outputs/author_accounts'


def file_sha(path):
    with path.open('rb') as f:
        return hashlib.file_digest(f,'sha256').hexdigest()


def verify_author():
    hints=pd.read_parquet(BASE/'prompts.parquet').set_index('signal_date').sort_index()
    masks=pd.read_parquet(BASE/'author_masks.parquet').set_index('signal_date').sort_index()
    registered=pd.read_parquet(ROOT/'outputs/signals/alpha101/h5/masks.parquet',columns=['signal_date'])
    pd.testing.assert_index_equal(registered.set_index('signal_date').index,hints.index)
    pd.testing.assert_index_equal(hints.index,masks.index)
    assert len(masks)==1391 and masks.index.is_unique
    profiles=json.loads((BASE/'profiles.json').read_text())
    source=json.loads((ROOT/'outputs/features/alpha101/author_source_receipt.json').read_text())
    response_paths=sorted((BASE/'responses/compact').glob('*.json'))
    assert len(response_paths)==len(masks)
    for p in response_paths:
        raw=json.loads(p.read_text())
        t=pd.Timestamp(p.stem)
        assert pd.Timestamp(raw['execution'])==hints.at[t,'execution'] and pd.Timestamp(raw['signal_date'])==t
        assert raw['prompt_sha256']==hashlib.sha256(hints.at[t,'compact'].encode()).hexdigest()
        assert raw['model_revision']==source['weights_revision'] and raw['source_revision']==source['code_commit']
        assert raw['probe'] is False
        r=masks.loc[t]
        candidates=profiles[str(t.to_period('Q'))]['candidates']
        for selection in (r.selected,r['static'],r['random']):
            assert len(selection)==r.active_n==len(set(selection)) and set(selection)<=set(candidates)
        assert list(r['static'])==candidates[:r.active_n]
        if r.format_fallback:
            assert list(r.selected)==list(r['static'])
    acc=pd.read_csv(ACCOUNT/'current_summary.csv',dtype={'pool':str})
    yearly=[]
    for pool in ('300','800','800ex300'):
        src=BASE/f'{pool}.parquet'
        key=file_sha(src)
        rows=acc[acc.pool.eq(pool)]
        assert rows.source_sha256.eq(key).all()
        assert set(rows.fee_scheme)=={'paper','project','double','zero'}
        assert len(rows)==16*(3 if pool=='300' else 4)
        assert rows.ledger_error.max()<1e-8
        for r in rows[rows.scope=='paper2025'].itertuples():
            home=ACCOUNT/pool/key[:16]/r.scope/str(r.segment)/r.arm/r.fee_scheme
            nav=pd.read_parquet(home/'daily.parquet',columns=['nav']).nav
            assert np.isclose(nav.iloc[-1]-1,r.net,rtol=0,atol=1e-12)
            yearly.append((pool,r.arm,r.fee_scheme,nav.index[0],nav.index[-1],r.net))
    assert len(yearly)==48
    # From raw NAVs, independently derive the author minus equal-count static
    # draw distribution for the primary pool and paper fee schedule.
    days=pd.read_csv(ROOT/'outputs/account_summary/calendar_300.csv',parse_dates=['date']).date
    month_ends=days.groupby(days.dt.to_period('M')).max()
    sha=file_sha(BASE/'300.parquet')
    directory=ACCOUNT/'300'/sha[:16]
    samples=np.zeros(10000)
    rnd=np.random.default_rng(4401)
    pairs=[]
    for seg in (1,2):
        frames=[]
        for arm in ('author','author_static_n'):
            fp=directory/f'history_{seg}/1'/arm/'paper/daily.parquet'
            nv=pd.read_parquet(fp,columns=['nav']).nav
            monthly=nv.reindex(month_ends)
            frames.append(monthly.pct_change(fill_method=None))
        series=(frames[0]-frames[1]).dropna().to_numpy()*10000
        n=len(series)
        draws=rnd.integers(n-2,size=(10000,(n+2)//3))
        blocks=(draws[:,:,None]+np.array([0,1,2])).reshape(10000,-1)[:,:n]
        samples+=series[blocks].sum(axis=1)
        pairs.extend(series)
    table=pd.read_csv(ACCOUNT/'current_contrasts.csv',dtype={'pool':str})
    published=table.query("pool=='300' and scope=='history' and fee_scheme=='paper' and segment=='all' and reference=='author_static_n'").iloc[0]
    assert len(pairs)==published.months==67
    low,high=np.quantile(samples/len(pairs),[.025,.975])
    np.testing.assert_allclose([np.mean(pairs),low,high],[published.net_bp,published.lo_bp,published.hi_bp],atol=1e-9)
    sets=masks.selected.map(lambda x:tuple(sorted(x)))
    quarters=masks.index.to_period('Q')
    changes=sum((g!=g.shift()).iloc[1:].sum() for _,g in sets.groupby(quarters))
    return dict(responses=len(response_paths),registered_decision_days=len(registered),paper_year_account_checks=len(yearly),
                independent_300_static_month_pairs=len(pairs),matched_account_segments=len(acc),max_account_error=float(acc.ledger_error.max()),
                prompt_hashes_verified=len(response_paths),formal_prompts_sha256=file_sha(BASE/'prompts.parquet'),
                factor_count_histogram={str(int(k)):int(v) for k,v in Counter(masks.active_n).items()},
                distinct_factor_sets=int(sets.nunique()),within_quarter_changes=int(changes),
                within_quarter_transitions=len(masks)-quarters.nunique(),empty=int(masks['empty'].sum()),
                format_fallbacks=int(masks.format_fallback.sum()),forward_observations=0)

if __name__=='__main__':
    print(json.dumps(verify_author(),indent=2))
