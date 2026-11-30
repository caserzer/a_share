"""Replace the one independently verified differing decode and replay its 300-pool ledger."""
import hashlib
import json
import numpy as np
import pandas as pd
from account44 import OUT, FEE, SEG300, kernel, market, run_book, target_grid

def compare():
    src=OUT/'signals/author/h5'
    probe=json.loads((src/'independent_count_outlier.json').read_text())['dates']
    assert len(probe)==1
    r=probe[0];dt=pd.Timestamp(r['date'])
    decision=json.loads((src/f'responses/compact/{dt.date()}.json').read_text())
    assert decision['prompt_sha256']==r['inputs_sha256']
    assert decision['selected']==r['main_selected']
    masks=pd.read_parquet(src/'author_masks.parquet').set_index('signal_date')
    assert list(masks.at[dt,'selected'])==decision['selected']
    with (src/'300.parquet').open('rb') as f:
        source_hash=hashlib.file_digest(f,'sha256').hexdigest()
        f.seek(0);frame=pd.read_parquet(f)
    valid=frame[frame.active_n>0].copy()
    q=str(dt.to_period('Q'));stat=OUT/'signals/alpha101/h5'
    names=json.loads((src/'profiles.json').read_text())[q]['candidates']
    mod=json.loads((stat/'models.json').read_text())[q]
    direct=r['direct_selected'];n=len(direct)
    rng=np.random.default_rng(np.random.SeedSequence([4401,5,dt.toordinal(),44]))
    draw=rng.choice(names,size=n,replace=False).tolist()
    alternative={'author':direct,'author_static_n':names[:n],'author_random_n':draw}
    old={'author':'selected','author_static_n':'static','author_random_n':'random'}
    contributions=pd.read_parquet(stat/f'contributions/300/{q}.parquet',filters=[('signal_date','=',dt)]).set_index('instrument')
    day=valid[valid.signal_date==dt].copy()
    assert set(contributions.index)==set(day.instrument)
    m=market(False);fn=kernel();trade_day=int(day.entry_idx.iloc[0])
    expected=json.loads((src/f'responses/compact/{dt.date()}.json').read_text())['execution']
    assert pd.Timestamp(expected)==m.days[trade_day]
    rows=[]
    for arm,factors in alternative.items():
        base_grid=target_grid(m,valid,arm,'Top10')
        scored=contributions[factors].sum(axis=1)+mod['candidate_intercept']
        updated=day.assign(**{arm:day.instrument.map(scored)})
        single=target_grid(m,updated,arm,'Top10')
        ids=base_grid[0].copy()
        ids[trade_day]=single[0][trade_day]
        assert single[1][trade_day]==base_grid[1][trade_day]
        overlap=len(set(ids[trade_day])&set(base_grid[0][trade_day]))
        if arm=='author':
            assert overlap==int(pd.read_csv(src/'independent_count_target_check.csv').iloc[0].overlapping_top10)
        for scheme in ('paper','project'):
            recorded=OUT/f'author_accounts/300/{source_hash[:16]}/history_1/1/{arm}/{scheme}/daily.parquet'
            base=pd.read_parquet(recorded)
            revised,_,err=run_book(m,fn,(ids,base_grid[1]),SEG300[0],5,FEE[scheme])
            assert base.index.equals(revised.index)
            before=base.index<m.days[trade_day]
            assert np.array_equal(base.nav[before],revised.nav[before])
            original=base.nav.iloc[-1];changed=revised.nav.iloc[-1]
            rows.append(dict(signal=dt,execution=m.days[trade_day],scheduled_exit=m.days[trade_day+5],
                             prompt_sha256=r['inputs_sha256'],base_scores_sha256=source_hash,
                             pool='300',segment=1,arm=arm,fee_scheme=scheme,
                             original_factors=' '.join(masks.at[dt,old[arm]]),replacement_factors=' '.join(factors),
                             overlapping_top10=overlap,start=base.index[0],end=base.index[-1],
                             original_nav=original,replacement_nav=changed,terminal_delta=changed-original,
                             terminal_delta_bp=(changed-original)*1e4,
                             delta_exit_day_nav=revised.nav.at[m.days[trade_day+5]]-base.nav.at[m.days[trade_day+5]],
                             original_fees=base.fee.sum(),replacement_fees=revised.fee.sum(),ledger_error=err))
    table=pd.DataFrame(rows)
    table.to_csv(OUT/'author_accounts/single_decode_sensitivity.csv',index=False)
    print(table[['arm','fee_scheme','terminal_delta_bp']].to_string(index=False))
if __name__=='__main__':
    compare()
