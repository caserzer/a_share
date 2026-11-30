"""Audit the strict panel actually available to EP46 before applying the sector rank floor."""
from context46 import *
from engine import LOCAL
import json
import hashlib


def run():
    root=E43/'outputs/fundamental'
    strict=pd.read_parquet(root/'strict/panel.parquet',columns=['instrument','signal_date','industry','EP'])
    assert not strict.duplicated(['instrument','signal_date']).any()
    weak=pd.read_parquet(next(PENDING.glob('36_*/private/market.parquet'))).close.pct_change(60,fill_method=None).lt(0)
    full=full_index().pct_change(fill_method=None)
    narrow=pd.read_parquet(E45/'followup_r2/results/defensive_inputs.parquet')
    scores=pd.read_parquet(E42/'state/results/wide_scores.parquet',columns=['instrument','signal_date'])
    scores=scores[scores.signal_date.dt.year.isin([2022,2023])].copy()
    price=pd.read_parquet(LOCAL/'qfq_close.parquet').pct_change(fill_method=None)
    beta={}
    for name in scores.instrument.unique():
        pair=pd.concat([price[name],full],axis=1,join='inner').dropna()
        y,x=pair.iloc[:,0],pair.iloc[:,1]
        beta[name]=(y.rolling(60).cov(x)/x.rolling(60).var()).reindex(price.index,method='ffill')
    betas=pd.DataFrame(beta)
    scores['beta']=betas.to_numpy()[betas.index.get_indexer(scores.signal_date),betas.columns.get_indexer(scores.instrument)]
    scores['weak']=scores.signal_date.map(weak)
    records=json.loads((RESULT/'disclosures/financial/index_receipts.json').read_text())
    recovered={x['instrument'] for x in records if x['status']=='catalogued'}
    tables=[];summaries=[];issuers=[]
    for pool,g in [('300',narrow),('800',scores)]:
        g=g[g.signal_date.dt.year.isin([2022,2023])].copy()
        source=strict.drop(columns='industry') if 'industry' in g else strict
        g=g.merge(source.rename(columns={'EP':'strict_earnings_yield'}),how='left',on=['instrument','signal_date'],validate='1:1')
        g['industry']=g.industry.fillna('未知')
        issuers.append(g[['instrument']].drop_duplicates().assign(pool=pool))
        g=g[g.weak].copy()
        g['unknown_beta']=g.beta.isna()
        g['low']=g.beta.lt(.7)
        g['eligible']=1
        # Profit yield is a necessary member of the strict four-way intersection.
        # Refuse to infer a zero intersection if that upper bound ever becomes nonzero.
        assert not g.strict_earnings_yield.notna().any(),'certified EP now exists: complete the four-way date joins'
        g['certified_raw']=0
        g['certified_rankable']=0
        if pool=='300':
            g['proxy_raw']=g.low & g[['lowvol','div_yield','EP','quality']].notna().all(axis=1)
            n=g.groupby(['signal_date','industry']).quality.transform('count')
            g['proxy_rank5']=g.proxy_raw & (n>=5)
            g['proxy_rank10']=g.proxy_raw & (n>=10)
        cols=[k for k in ['eligible','unknown_beta','low','certified_raw','certified_rankable','proxy_raw','proxy_rank5','proxy_rank10'] if k in g]
        by=g.groupby(['signal_date','industry'])[cols].sum().reset_index().assign(pool=pool)
        tables.append(by)
        for year,v in g.groupby(g.signal_date.dt.year):
            row={k:int(v[k].sum()) for k in cols}
            # Only these issuers can gain newly documented financial facts in this source refresh.
            row['optimistic_new_financial_stock_days']=int((v.low & v.instrument.isin(recovered)).sum())
            row['optimistic_post_refresh_ceiling']=row['optimistic_new_financial_stock_days']/row['low']
            assert row['optimistic_post_refresh_ceiling']<.85
            summaries.append(dict(pool=pool,year=year,weak_days=v.signal_date.nunique(),**row,coverage=row['certified_raw']/row['low']))
    pd.concat(tables,ignore_index=True).to_parquet(RESULT/'pit_sector_day.parquet',index=False)
    pd.concat(issuers).to_csv(RESULT/'pit_issuers.csv',index=False)
    pd.DataFrame(summaries).to_csv(RESULT/'pit_coverage.csv',index=False)
    files=list((root/'primary_cells').glob('*.json'))
    parsed=0;pdfs=0
    for file in files:
        row=json.loads(file.read_text())
        if row.get('sha256') and file.with_suffix('.pdf').exists():
            assert hashlib.sha256(file.with_suffix('.pdf').read_bytes()).hexdigest()==row['sha256']
            pdfs+=1
        parsed+=row['status']=='parsed'
    (RESULT/'pit_inventory.json').write_text(json.dumps(dict(original_receipts=len(files),parsed=parsed,hashed_pdfs=pdfs,
        catalog_status=pd.read_csv(root/'strict/issuer_status.csv').index_status.str.split().str[0].value_counts().to_dict(),
        raw_ep_upper_bound=0),indent=2))


if __name__=='__main__':
    run()
