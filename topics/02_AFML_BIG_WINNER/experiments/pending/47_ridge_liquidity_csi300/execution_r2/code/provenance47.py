from paths47 import *
import csv,os,sys
from functools import lru_cache
@lru_cache(maxsize=None)
def sha(f):return digest(f)
def run():
    sys.path.insert(0,str(ROOT/'code'))
    from verify_registration import verify
    assert verify(ROOT/'registration.sha256')==21 and verify(ROOT/'revisions/1/registration.sha256',True)==17
    frozen={}
    for manifest in ['input_sha256.csv','artifact_sha256.csv']:
        for row in csv.DictReader((E46/manifest).open()):
            frozen[(E46/row['path']).resolve()]=row['sha256']
    inputs=set();inputs.update((E46/x) for x in ['input_sha256.csv','artifact_sha256.csv'])
    for base in [PRIVATE,WIDE]:
        inputs.update(base/(k+'.parquet') for k in ['close','qfq_close','open','qfq_open','money','volume','turnover_rate','opening_trade_status_v2','vendor_trade_status','daily_members','limits/daily','suspensions/daily'])
    inputs.update([PRIVATE/'features.parquet',PRIVATE/'labels.parquet',PRIVATE/'market.parquet',WIDE/'wide_features.parquet',PRIVATE/'net_excess_20261116/H00300.CSI.json',E46/'results/scores_h5.parquet',E46/'results/sleeves_daily.parquet',ep(42)/'state/results/scores.parquet',OLD/'outputs/folds.csv',ep(41)/'sources/n1/five_minute_daily.parquet',ep(41)/'sources/n1/fetch5.py',ep(46)/'followup_v2/results/E2b/raw5.parquet',ep(46)/'followup_v2/results/E2b/raw5_receipts.csv',ep(46)/'followup_v2/results/sources/index_classify/SW2014.json.gz',ep(46)/'followup_v2/results/sources/stock_basic.parquet',ep(46)/'followup_v2/results/sources/daily.parquet',next(ep(40).glob('lightgbm/followup/csi800_69/results/scores.parquet'))])
    for region in ['300','800']:
        inputs.add(E44/(region+'.parquet'))
        meta=E44/f'sources_{region}.csv'
        inputs.add(meta)
        for r in pd.read_csv(meta).itertuples():
            f=Path(r.path)
            if f.exists():assert sha(f)==r.sha256
    d=Path.home()/'.cache/a_share'
    inputs.update(d/f'ep30_d2/backfill_v2/normalized/{x}.parquet' for x in ['corporate_actions','rights_issues'])
    inputs.update(d/'ep32'/x for x in ['extension_v2/sources/legacy_catalog.parquet','extension_v2/sources/legacy_members.parquet','industry_v1/members.parquet'])
    for name in ['Rbuf','H5_T10','H5_T30']:
        inputs.update((E46/f'results/books/{name}/project').glob('seg*'))
    inputs.update((PRIVATE/'style_caps_20261117').glob('[0-9]'*8+'.json'))
    inputs.update((RUN/'sources/dividend').glob('*.json.gz'))
    for row in pd.read_csv(RUN/'supplemental_sources.csv').itertuples():
        path=RUN/row.snapshot
        assert digest(path)==row.sha256
        inputs.add(path)
    for f in (ROOT/'registration.sha256').read_text().splitlines():inputs.add((ROOT/f.split(maxsplit=1)[1]).resolve())
    rows=[]
    for f in sorted(inputs):
        x=sha(f);expected=frozen.get(f.resolve())
        if expected:assert x==expected,f
        rows.append((os.path.relpath(f,RUN),f.stat().st_size,x,expected))
    pd.DataFrame(rows,columns=['path','bytes','sha256','upstream_EP46_sha256']).to_csv(RUN/'input_sha256.csv',index=False)
    artifacts=[p for p in RUN.rglob('*') if p.is_file() and 'sources' not in p.relative_to(RUN).parts and '__pycache__' not in p.parts and p.name!='artifact_sha256.csv' and p.suffix!='.log']
    pd.DataFrame([(p.relative_to(RUN),p.stat().st_size,sha(p)) for p in sorted(artifacts)],columns=['path','bytes','sha256']).to_csv(RUN/'artifact_sha256.csv',index=False)
if __name__=='__main__':run()
