"""Materialize the unchanged R78 and Alpha101 specifications on a source-versioned historical extension."""
from extension_collect import *
def main():
    sys.path.insert(0,str(E46/"code"))
    import forward_features
    from forward_features import materialize,Engine
    from inspect import getfile
    assert (RUN/"seals/history_A.json").is_file()
    folder=DEST/"source_compatible"
    base=folder/"forward/input_checks"/SIGNAL
    bars=json.loads((base/"bars/receipt.json").read_text())
    assert all("error" not in v for k in ("bars","factors") for v in bars[k])
    dates=pd.DatetimeIndex(pd.to_datetime(table(raw(DEST/"trade_cal_SSE.json.gz")).query("is_open==1").cal_date))
    mem=pd.concat([pd.read_csv(p) for p in (base/"membership").glob("*.csv")])
    assert mem.groupby("updateDate").code.nunique().eq(300).all()
    needed=set(dates[(dates>="2026-10-12")&(dates<=SIGNAL)].to_period("W-SUN").start_time)
    assert needed<=set(pd.to_datetime(mem.updateDate))
    files=[p for p in DEST.rglob("*") if p.is_file() and "preparation" not in p.parts]
    files.extend([RUN/"seals/history_A.json",Path(__file__),Path(forward_features.__file__),Path(getfile(Engine)),Path(materialize.__file__),Path(getfile(forward_features.compute))])
    record=dict(input_files={str(p.resolve().relative_to(ROOT.parent)):digest(p) for p in sorted(files)},build_signal=SIGNAL)
    path=RUN/"seals/feature_inputs.json"
    if path.exists(): assert json.loads(path.read_text())==record
    else:jsonout(path,record)
    forward_features.RUN=folder
    forward_features.run(SIGNAL)
if __name__=="__main__":main()
