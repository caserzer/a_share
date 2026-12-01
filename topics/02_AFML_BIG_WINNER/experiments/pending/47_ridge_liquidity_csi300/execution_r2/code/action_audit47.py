from broker47 import Market
from paths47 import *
def run(pool):
    m=Market(pool)
    lo,hi=DAYS.get_indexer(pd.to_datetime(['2021-01-11','2026-10-12']))
    events={(i+lo,j) for i,j in zip(*np.where(m.factor_jump[lo:hi+1]))}
    missing=[(DAYS[i],m.symbols[j],'unexplained_factor') for i,j in events-m.covered-m.rights]
    missing.extend((DAYS[i],m.symbols[j],'unresolved_distribution') for i,j in m.unresolved if lo<=i<=hi)
    f=pd.DataFrame(missing,columns=['date','instrument','reason']).sort_values(['date','instrument'])
    f.to_csv(OUT/f'action_gaps_{pool}.csv',index=False)
    print(pool,len(f));print(f.head(6).to_string(index=False))
if __name__=='__main__':
    for pool in SEG: run(pool)
