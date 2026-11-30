"""Check the registered source set, independent paths, source receipts and forward boundary."""
import gzip,json,hashlib,subprocess
from pathlib import Path
from context46 import *
from rotation_accounts import accept
import rotation_accounts


def run():
    registration=subprocess.run(['sha256sum','-c','registration.sha256'],cwd=REG,capture_output=True,text=True,check=True)
    rotation_accounts.RES=RESULT
    accept()
    tests=subprocess.run([sys.executable,'-m','pytest','-q','tests'],cwd=REG,capture_output=True,text=True,check=True)
    (RESULT/'test_log.txt').write_text(tests.stdout)
    stats=pd.read_csv(RESULT/'book_checks.csv')
    assert stats.days.eq(stats.expected).all() and stats.cash_nav_error.max()<1e-8
    assert stats.reference_error.dropna().abs().max()==0
    cs=pd.read_csv(RESULT/'contrasts.csv')
    assert set(cs.query("stage=='all' and comparison.str.startswith('I1')").n)=={66}
    assert set(cs.query("stage=='all' and not comparison.str.startswith('I1')").n)=={67}
    paths=pd.read_csv(RESULT/'industry/coverage.csv')
    assert len(paths)==2*3*202 and paths['last'].eq(paths.scheduled).all()
    sec=pd.read_parquet(RESULT/'industry/sector_attribution.parquet')
    assert sec.query("sector=='银行'").mean_stock_weight.max()>0
    with np.load(RESULT/'industry/plans.npz') as g:
        matched_fraction=(g['peers']>=0).sum()/100/g['denom'].sum()
        assert abs(matched_fraction-7361.97/8823)<1e-12
    orig=pd.read_parquet(RESULT/'disclosures/catalog/originals.parquet')
    good=orig.dropna(subset=['sha256'])
    for row in good.itertuples():
        assert hashlib.sha256((RESULT/'disclosures/catalog'/row.path).read_bytes()).hexdigest()==row.sha256
    # Status snapshot, never turn a local timestamp request into an accepted decision.
    receipt=list((RUN/'forward/accepted').glob('inception.json'))
    row=dict(registered_files=len(registration.stdout.splitlines()),historical_accounts=len(stats),
        highest_cash_nav_error=stats.cash_nav_error.max(),references_verified=stats.reference_error.count(),
        industry_paths=len(paths),caliper_seat_coverage=matched_fraction,implementation_PDFs=len(good),implementation_PDF_gaps=len(orig)-len(good),
        accepted_forward_inceptions=len(receipt),mature_forward_h10=0)
    (RESULT/'verification.json').write_text(json.dumps(row,indent=2,default=int))
    print(row)


if __name__=='__main__':run()
