"""Publish the current model-output fingerprint alongside all account and matched comparisons."""
import numpy as np
import pandas as pd

from account44 import OUT
from paired44 import stats

def aggregate():
    home=OUT/'author_accounts'
    receipt=pd.read_csv(OUT/'signals/author/h5/transfer_receipt.csv',dtype={'pool':str})
    blocks={key:[] for key in ['summary','monthly','annual','rank_summary']}
    for r in receipt.itertuples():
        root=home/r.pool/r.sha256[:16]
        for key,rows in blocks.items():
            frame=pd.read_csv(root/f'{key}.csv',dtype={'pool':str})
            if key=='summary':
                assert frame.source_sha256.eq(r.sha256).all()
                assert set(frame.fee_scheme)=={'paper','project','zero','double'}
                assert np.max(abs(frame.cost_drag[frame.fee_scheme=='zero']))<1e-12
            rows.append(frame.assign(pool=r.pool,source_sha256=r.sha256))
    tables={key:pd.concat(v,ignore_index=True) for key,v in blocks.items()}
    m=tables['monthly'].copy()
    m['account_scope']=np.where(m.scope.eq('paper2025'),'paper2025','history')
    m['segment']=m.scope+'_'+m.segment.astype(str)
    results=[];pairs=[]
    for key,g in m.groupby(['pool','account_scope','fee_scheme']):
        wide=g.pivot(index=['segment','month'],columns='arm',values='net').sort_index()
        for ref in ['author_static_n','author_random_n','equal']:
            tag=dict(pool=key[0],scope=key[1],fee_scheme=key[2],reference=ref)
            paired=wide[['author',ref]].dropna().reset_index()
            paired['diff_bp']=1e4*(paired.author-paired[ref])
            if paired.empty:
                continue
            pairs.append(paired.rename(columns={ref:'reference_net','author':'author_net'}).assign(**tag))
            for seg,part in [('all',paired),*paired.groupby('segment')]:
                results.append(dict(**tag,segment=seg,**stats(part,True)))
    if len(results):
        tables['contrasts']=pd.DataFrame(results)
        tables['paired_months']=pd.concat(pairs,ignore_index=True)
    for key,frame in tables.items():
        dest=home/f'current_{key}.csv'
        tmp=dest.with_suffix('.partial')
        frame.to_csv(tmp,index=False);tmp.replace(dest)
    print({k:len(f) for k,f in tables.items()})
if __name__=='__main__':
    aggregate()
