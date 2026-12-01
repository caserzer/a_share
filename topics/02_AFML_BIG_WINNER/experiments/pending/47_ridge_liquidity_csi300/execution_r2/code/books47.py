from broker47 import Market,replay,tests
from paths47 import *
import multiprocessing as mp,sys
def one(task):
    arm,capital,segment=task
    replay(MARKET,SCORES,arm,capital,segment,POOL)
if __name__=='__main__':
    tests();POOL=sys.argv[1];MARKET=Market(POOL)
    assert len(MARKET.sourced)==len(MARKET.symbols)
    SCORES=pd.read_parquet(OUT/f'scores_{POOL}.parquet')
    arms=list(ARMS) if POOL=='300' else ['transfer_A','transfer_B','A','B']
    tasks=[(arm,cap,seg) for arm in arms for cap in ([5000000,2000000,20000000] if POOL=='300' and arm in ['A','B'] else [5000000]) for seg in range(1,len(SEG[POOL])+1)]
    with mp.get_context('fork').Pool(4) as workers:
        workers.map(one,tasks,chunksize=1)
