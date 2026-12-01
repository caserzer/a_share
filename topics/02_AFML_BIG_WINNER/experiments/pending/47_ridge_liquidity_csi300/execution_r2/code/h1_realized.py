"""Attribute the whole frozen project book using its own open and close marks."""
from paths47 import *
import sys
sys.path[:0]=[str(E46/'code'),str(PRIVATE/'vendor')]
from equity46 import book43
from collections import defaultdict
def run():
    m=book43.book(False)
    t=pd.read_parquet(OUT/'h1_order_trace.parquet')
    output=[]
    for (arm,seg),g in t.groupby(['book','segment']):
        st,en=SEG['300'][seg-1];a,b=DAYS.get_indexer(pd.to_datetime([st,en]))
        d=pd.read_parquet(E46/f'results/books/{arm}/project/seg{seg}.parquet')
        events={k:v for k,v in g.groupby('day')}
        held={};maxerr=0
        def book(tag,entry,day,gross,fee):
            age=day-entry
            horizon=('first5' if age<5 else 'second5' if age<10 else 'later')
            k=(*tag,horizon)
            acc[k][0]+=gross;acc[k][1]+=fee
        for i in range(a,b+1):
            acc=defaultdict(lambda:[0.,0.]);opening=m.planes[0][i]
            close=m.planes[1][i] if i<b else opening;prior=m.planes[1][i-1]
            for (phase,j),(qty,tag,entry) in held.items():
                book(tag,entry,i-1,qty*(opening[j]-prior[j]),0)
            if i in events:
                for r in events[i].itertuples():
                    key=(r.phase,r.stock);existing=held.get(key)
                    assert abs((existing[0] if existing else 0)-r.old_units)<1e-12
                    tag=(r.band,r.impact,r.inverse_adv,r.kind)
                    if r.target>0: newtag,newentry=tag,i
                    elif existing: _,newtag,newentry=existing
                    else:newtag,newentry=tag,i
                    fee_tag,fee_entry=(existing[1],existing[2]) if existing and r.flow<0 else (newtag,newentry)
                    book(fee_tag,fee_entry,i if r.flow>=0 else i-1,0,r.fee)
                    if r.units>1e-15:held[key]=(r.units,newtag,newentry)
                    else:held.pop(key,None)
            for (_,j),(qty,tag,entry) in held.items():book(tag,entry,i,qty*(close[j]-opening[j]),0)
            gross=sum(x[0] for x in acc.values());fees=sum(x[1] for x in acc.values())
            maxerr=max(maxerr,abs(gross-d.gross_pnl.iloc[i-a]),abs(fees-d.fee.iloc[i-a]))
            for k,(pnl,cost) in acc.items():output.append((arm,seg,DAYS[i],*k,pnl,cost,pnl-cost))
        assert maxerr<1e-8,(arm,seg,maxerr)
    z=pd.DataFrame(output,columns='book segment date band impact inverse_adv kind window gross_pnl fee net_pnl'.split())
    write(z,'h1_actual_daily');rows=[]
    for col in ['impact','inverse_adv']:
        v=z.groupby(['book','band',col,'kind','window'])[['gross_pnl','fee','net_pnl']].sum().reset_index().rename(columns={col:'stratum'})
        rows.append(v.assign(scheme=col))
    pd.concat(rows).to_csv(OUT/'h1_actual_attribution.csv',index=False)
if __name__=='__main__':run()
