"""Reconcile schedule-grid coverage to the native finite-window rotation contract at the right edge."""
import baskets
import funding_diagnostics
import env54 as env
from env54 import *
from books50 import c

def native_active(i,rs,ph):
    result={}
    for leg,count,hold,offset in (("ridge",rs,10,ph%(10//rs)),("h5",5,5,0)):
        p=c.active_sleeve_for_session(i,A,B,hold_sessions=hold,sleeves=count,phase_offset=offset)
        if p is not None: result[leg]=p
    return result

def main():
    original=OUT
    validated=OUT/"diagnostics"
    validated.mkdir(exist_ok=True)
    for mod in (env,baskets,funding_diagnostics):
        mod.OUT=validated
        mod.active=native_active
    # Raw accounts and their frozen historical entry paths are unchanged.
    baskets.main()
    four=funding_diagnostics.d4();five=funding_diagnostics.d5()
    jsonout(validated/"D45_gates.json",five|{"sale_cash":four})
    for k in ("D3_gates","D45_gates"):
        assert json.loads((validated/(k+".json")).read_text())==json.loads((original/(k+".json")).read_text())
    actual=pd.read_parquet(validated/"D3_rotations.parquet")
    grid=pd.read_parquet(original/"D3_rotations.parquet")
    removed=grid.merge(actual[["phase","leg","i"]],how="left",on=["phase","leg","i"],indicator=True).query("_merge=='left_only'")
    assert removed.coverage.eq("outside_segment").all()
    removed.drop(columns="_merge").to_csv(validated/"terminal_grid_omissions.csv",index=False)
if __name__=="__main__": main()
