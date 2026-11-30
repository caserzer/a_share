"""Apply the frozen author choices and matched masks to all three original Alpha101 domains."""
import hashlib
import json
from pathlib import Path

import numpy as np
import pandas as pd
from account44 import OUT

AUTHOR=OUT/'signals/author/h5'
STAT=OUT/'signals/alpha101/h5'
KEY=['signal_date','instrument','entry_idx']
ARMS={'author':'selected','author_static_n':'static','author_random_n':'random'}

def score():
    with (AUTHOR/'author_masks.parquet').open('rb') as f:
        mask_digest=hashlib.file_digest(f,'sha256').hexdigest()
        f.seek(0)
        masks=pd.read_parquet(f).set_index('signal_date').sort_index()
    assert masks.index.is_unique
    for k in ARMS.values():
        assert masks[k].map(len).equals(masks.active_n)
    models=json.loads((STAT/'models.json').read_text())
    receipts=[]
    for pool in ['300','800','800ex300']:
        frame=pd.read_parquet(STAT/f'{pool}.parquet',columns=KEY+['h_label','maturity'])
        frame=frame[frame.signal_date.isin(masks.index)].copy()
        quarterly=[]
        for q,rows in frame.groupby(frame.signal_date.dt.to_period('Q'),sort=True):
            model=models[str(q)]
            names=[model['columns'][j] for j in model['candidate']]
            x=pd.read_parquet(STAT/f'contributions/{pool}/{q}.parquet')
            g=rows.merge(x,on=['signal_date','instrument'],validate='1:1',how='left')
            vals=g[names].to_numpy()
            assert np.isfinite(vals).all()
            days=pd.Index(g.signal_date.unique())
            indices=days.get_indexer(g.signal_date)
            choices=masks.loc[days]
            for col,mask in ARMS.items():
                bits=np.array([[n in active for n in names] for active in choices[mask]])
                assert (bits.sum(axis=1)==choices.active_n.to_numpy()).all()
                rows=rows.assign(**{col:(vals*bits[indices]).sum(axis=1)+model['candidate_intercept']})
            rows=rows.assign(active_n=choices.active_n.to_numpy()[indices])
            quarterly.append(rows)
        result=pd.concat(quarterly,ignore_index=True)
        dest=AUTHOR/f'{pool}.parquet'
        err=np.nan
        if pool=='300':
            with dest.open('rb') as f:
                digest=hashlib.file_digest(f,'sha256').hexdigest()
                f.seek(0)
                expected=pd.read_parquet(f).sort_values(KEY).reset_index(drop=True)
            base=result.sort_values(KEY).reset_index(drop=True)
            pd.testing.assert_frame_equal(expected[KEY],base[KEY])
            a=expected[list(ARMS)].to_numpy();b=base[list(ARMS)].to_numpy()
            err=np.max(abs(a-b));assert err<1e-9,err
            np.testing.assert_array_equal(expected.active_n,base.active_n)
        else:
            tmp=dest.with_suffix('.partial')
            result.to_parquet(tmp,index=False,compression='zstd')
            tmp.replace(dest)
            digest=hashlib.sha256(dest.read_bytes()).hexdigest()
        receipts.append(dict(pool=pool,rows=len(result),days=result.signal_date.nunique(),
                             source_mask_days=len(masks),mask_sha256=mask_digest,first=result.signal_date.min(),last=result.signal_date.max(),
                             author_native_300_max_error=err,
                             sha256=digest))
    pd.DataFrame(receipts).to_csv(AUTHOR/'transfer_receipt.csv',index=False)

if __name__=='__main__':
    score()
