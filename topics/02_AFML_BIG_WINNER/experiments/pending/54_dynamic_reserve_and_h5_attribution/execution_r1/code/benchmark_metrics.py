"""Match index returns to identical clock marks and preserve an explicit unavailable opening value."""
from extended_market import *
def main():
    official=pd.DataFrame(raw(RUN/"benchmark_sources/H00300.json.gz")["data"])
    official.index=pd.to_datetime(official.tradeDate);official=official.sort_index()
    assert set(official.indexCode)=={"H00300"}
    levels=benchmark(); both=levels.index.intersection(official.index)
    np.testing.assert_allclose(official.loc[both,"close"],levels.loc[both],rtol=0,atol=.0051)
    z=pd.read_parquet(OUT/"daily_accounts.parquet");out=[]
    for (arm,ph),g in z.groupby(["arm","phase"]):
        nav=g.set_index("date").nav;origin=levels.at[DAYS[A-1]]
        for label,when,kind in [("historical_original_last_close",DAYS[B-1],"close"),("historical_terminal_open",DAYS[B],"open")]:
            value=official.at[when,kind]
            valid=pd.notna(value);sr=nav.at[when]/CAP-1;ri=value/origin-1 if valid else np.nan
            out.append(dict(arm=arm,phase=ph,comparison=label,base_date=DAYS[A-1],end=when,mark=kind,strategy_net=sr,
                            index_return=ri,excess=sr-ri if valid else np.nan,status="OBSERVED" if valid else "INDEX_OPEN_UNAVAILABLE"))
    csv("benchmark_matched_clocks",out)
    close=official.loc[DAYS[B]:pd.Timestamp(END),"close"]
    close.to_csv(EXT/"official_benchmark_closes.csv",header=["H00300_close"])
    print("official dates",len(close),"matched latest",str(close.index[-1].date()),"historical open",official.at[DAYS[B],"open"])
if __name__=="__main__":main()
