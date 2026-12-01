"""EP47 daily-open pooled broker with separate sleeve cash, due dates and dated entitlements."""
from paths47 import *
from collections import defaultdict
import gzip,sys
from features47 import D2
from actionterms47 import terms

def charges(value,date,buy):
    if value<=0: return 0.,0.,0.
    def cents(x):return np.floor(x*100+.500000001)/100
    return max(5.,cents(value*.0003)), cents(value*(.00002 if date<'2022-04-29' else .00001)), 0. if buy else cents(value*(.001 if date<'2023-08-28' else .0005))
def lots(wanted,held,star):
    if wanted<0 and -wanted>=held-1e-7:
        return -int(round(held))
    qty=int(np.floor(abs(wanted)+1e-9))
    if star:
        qty=qty if qty>=200 else 0
    else:
        qty=qty//100*100
    return qty if wanted>=0 else -qty
def allocate(qty,weights):
    if not qty:return np.zeros(len(weights))
    parts=qty*weights/weights.sum()
    shares=np.floor(parts)
    residual=int(round(qty-shares.sum()))
    if residual:shares[np.argsort(shares-parts,kind='stable')[:residual]]+=1
    return shares
def split_order(delta,held,price,date,canbuy,cansell,star):
    buys=np.maximum(delta,0)*canbuy; sells=np.maximum(-delta,0)*cansell
    buy=buys.sum();sell=sells.sum();net=buy-sell
    cross=int(np.floor(min(buy,sell)+1e-9))
    buyer=allocate(cross,buys);seller=allocate(cross,sells)
    executed=lots(net,held,star)
    residual=np.maximum(0,(buys-buyer) if executed>=0 else (sells-seller))
    ext=np.sign(executed)*allocate(abs(executed),residual)
    fees=np.array(charges(abs(executed)*price,date,executed>0))
    phasefee=allocate(int(round(fees.sum()*100)),abs(ext))/100
    return buyer-seller+ext,ext,fees,phasefee
class Market:
    def __init__(self,pool):
        base=PRIVATE if pool=='300' else WIDE
        def read(k): return pd.read_parquet(base/(k+'.parquet'))
        close=read('close');op=read('open');self.symbols=close.columns
        status=read('opening_trade_status_v2')
        lim=pd.read_parquet(base/'limits/daily.parquet')
        lim['instrument']=lim.ts_code.str[-2:]+lim.ts_code.str[:6];lim['date']=pd.to_datetime(lim.trade_date)
        up,down=[lim.pivot(index='date',columns='instrument',values=k).reindex_like(close) for k in ['up_limit','down_limit']]
        known=op.gt(0)&status.eq(1)&up.gt(down)&read('qfq_open').gt(0)
        self.buy=(known&op.lt(up-1e-6)).to_numpy()
        self.sell=(known&op.gt(down+1e-6)).to_numpy()
        events=pd.read_parquet(PRIVATE/'suspensions/daily.parquet')
        ev=events[events.suspend_type.eq('S') & (events.suspend_timing.isna()|events.suspend_timing.eq(''))].copy()
        ev['instrument']=ev.ts_code.str[-2:]+ev.ts_code.str[:6]
        suspended=ev.assign(date=pd.to_datetime(ev.trade_date),flag=True).pivot_table(index='date',columns='instrument',values='flag',aggfunc='any').reindex_like(close).eq(True)
        mark=close.ffill(limit=20).where(suspended)
        self.op=op.fillna(mark).to_numpy();self.cl=close.fillna(mark).to_numpy()
        master=pd.read_parquet(RUN/'sources/ep46_followup_v2/sources/stock_basic.parquet').set_index('instrument').reindex(self.symbols)
        assert master.market.isin(['主板','创业板','科创板']).all() and master.list_date.notna().all()
        self.star=master.market.eq('科创板').to_numpy()
        listed=pd.to_datetime(master.list_date).to_numpy()
        delisted=pd.to_datetime(master.delist_date).to_numpy()
        calendar=DAYS.to_numpy()[:,None]
        live=(calendar>=listed)&(np.isnat(delisted)|(calendar<=delisted))
        self.buy &= live; self.sell &= live
        adjclose=read('qfq_close')
        factor=adjclose/close
        self.factor_jump=(factor.ffill().pct_change(fill_method=None).abs()>1e-8).to_numpy()
        # Frozen successor ratios and the original listing/valuation bridge.
        self.conversions={}
        for old,new,start,listing,ratio in [('SH600837','SH601211','2025-03-04','2025-03-17',.62),('SH601989','SH600150','2025-09-05','2025-09-16',.1339)]:
            if old not in self.symbols: continue
            i,j=DAYS.get_indexer([pd.Timestamp(start),pd.Timestamp(listing)])
            u,v=self.symbols.get_indexer([old,new]);assert v>=0
            self.op[i:j,u]=self.op[i:j,v]*ratio;self.cl[i:j,u]=self.cl[i:j,v]*ratio
            self.conversions[j]=(u,v,ratio)
        self.actions=defaultdict(list);self.covered=set();self.unresolved=set()
        local=pd.read_parquet(D2/'corporate_actions.parquet').dropna(subset=['ex_date'])
        self.sourced=set()
        for j,sym in enumerate(self.symbols):
            f=RUN/'sources/dividend'/(sym+'.json.gz')
            if not f.exists():continue
            self.sourced.add(j)
            rows,unknown=terms(sym,close[sym],adjclose[sym])
            for dt in unknown:self.unresolved.add((DAYS.get_loc(dt),j))
            for row in rows:
                rec,ex,pay,listing,ann=[pd.to_datetime(getattr(row,k)) for k in ['record_date','ex_date','pay_date','div_listdate','imp_ann_date']]
                i=DAYS.get_indexer([ex])[0]
                if i<0:continue
                self.covered.add((i,j)); div=float(row.cash_div_tax or 0.) if pd.notna(row.cash_div_tax) else 0.
                ratio=float(row.stk_div) if pd.notna(row.stk_div) else np.nansum([row.stk_bo_rate or 0.,row.stk_co_rate or 0.])
                if pd.isna(rec) or ann>ex or pd.isna(ann) or rec>=ex or (div and (pd.isna(pay) or pay<ex)) or (ratio and (pd.isna(listing) or listing<ex)):
                    self.unresolved.add((i,j));continue
                self.actions[i].append((j,DAYS.get_indexer([rec])[0],div,DAYS.searchsorted(pay) if div else i,ratio,DAYS.searchsorted(listing) if ratio else i))
        for row in local[local.instrument.isin(self.symbols)&local.ex_date.isin(DAYS)].itertuples():
            key=(DAYS.get_loc(row.ex_date),self.symbols.get_loc(row.instrument))
            if key not in self.covered:self.unresolved.add(key)
        self.rights=set()
        rights=pd.read_parquet(D2/'rights_issues.parquet')
        for row in rights[rights.ex_date.isin(DAYS)&rights.instrument.isin(self.symbols)].itertuples():
            self.rights.add((DAYS.get_loc(row.ex_date),self.symbols.get_loc(row.instrument)))
        # A resumed quote may first show an adjustment already booked during a suspension.
        explained=self.covered|self.rights
        obs=factor.notna().to_numpy()
        for i,j in zip(*np.where(self.factor_jump)):
            if i and not obs[i-1,j]:
                valid=np.flatnonzero(obs[:i,j])
                if len(valid) and any((h,j) in explained for h in range(valid[-1]+1,i+1)):
                    self.factor_jump[i,j]=False
        # During ex-date suspensions carry the ex-reference through the missing raw bars.
        opens=op.to_numpy();closes=close.to_numpy();sus=suspended.to_numpy()
        for i,items in self.actions.items():
            for j,rec,cash,pay,bonus,listing in items:
                if i>0 and sus[i,j] and not np.isfinite(closes[i,j]) and np.isfinite(self.cl[i-1,j]):
                    carry=(self.cl[i-1,j]-cash)/(1+bonus)
                    k=i
                    while k<len(DAYS) and sus[k,j] and not np.isfinite(closes[k,j]) and np.isfinite(self.cl[k,j]):
                        self.cl[k,j]=carry
                        if not np.isfinite(opens[k,j]):self.op[k,j]=carry
                        k+=1
class Gap(Exception):
    pass
def replay(m,scores,arm,capital,seg,pool):
    st,en=SEG[pool][seg-1];a,b=DAYS.get_indexer(pd.to_datetime([st,en]))
    ranked=scores.sort_values(['entry_idx',arm,'instrument'],ascending=[True,False,False])
    ranks={i:m.symbols.get_indexer(g.instrument) for i,g in ranked.groupby('entry_idx')}
    n=len(m.symbols);pos=np.zeros((10,n));due=np.zeros((10,n),int)
    cash=np.full(10,capital/10.);claims=defaultdict(list);pending=defaultdict(list)
    receivable=np.zeros(10);pending_shares=np.zeros_like(pos)
    recdates=defaultdict(set)
    for actions in m.actions.values():
        for j,r,*_ in actions:recdates[r].add(j)
    record={};daily=[];orders=[];goals=[];actionslog=[];holdings=[]; oldnav=float(capital)
    try:
        for i in range(a,b+1):
            date=str(DAYS[i].date());p=(i-a)%10
            if i in m.conversions:
                old,new,ratio=m.conversions[i]
                shares=pos[:,old].copy()
                if shares.sum()>1e-7:
                    converted=np.floor(shares.sum()*ratio+1e-8)
                    pos[:,new]+=allocate(converted,shares);pos[:,old]=0
                    due[:,new]=np.where(shares>0,np.maximum(due[:,new],due[:,old]),due[:,new])
                    actionslog.append((date,m.symbols[old],'merger',shares.sum(),converted))
            for j in np.flatnonzero((pos+pending_shares).sum(axis=0)>1e-7):
                if j not in m.sourced:raise Gap(f'distribution history missing {m.symbols[j]}')
                if (i,j) in m.unresolved or (m.factor_jump[i,j] and (i,j) not in m.covered and (i,j) not in m.rights):
                    raise Gap(f'unreconciled ex-date or adjustment {m.symbols[j]}')
                if not np.isfinite(m.op[i,j]) or not np.isfinite((m.op if i==b else m.cl)[i,j]):
                    raise Gap(f'held mark missing {m.symbols[j]}')
            for j,rec,div,pay,ratio,listing in m.actions.get(i,[]):
                shares=record.get((rec,j))
                if shares is None or shares.sum()<1e-7: continue
                if div:
                    val=shares*div;claims[pay].append((j,val));receivable+=val
                    actionslog.append((date,m.symbols[j],'cash_entitlement',shares.sum(),val.sum()))
                if ratio:
                    credit=allocate(int(np.floor(shares.sum()*ratio+1e-8)),shares)
                    pending_shares[:,j]+=credit;pending[listing].append((j,credit))
                    actionslog.append((date,m.symbols[j],'share_entitlement',shares.sum(),credit.sum()))
            for j,credit in pending.pop(i,[]):
                pos[:,j]+=credit;pending_shares[:,j]-=credit
                actionslog.append((date,m.symbols[j],'listed_shares',credit.sum(),0.))
            px=m.op[i];mark=(m.op if i==b else m.cl)[i]
            held=pos>1e-7;expired=held&(due<=i)
            candidates=ranks.get(i,[]);k=len(candidates)//10
            choice=[]
            if i+10<=b and k>0:
                retained=[j for j in candidates[:int(np.ceil(1.35*k))] if held[p,j]][:k]
                retained_set=set(retained)
                choice=(retained+[j for j in candidates if j not in retained_set])[:k]
            # The active sleeve can fund orders with available cash and current tradable assets.
            wealth=cash[p]+np.nansum((pos[p]+pending_shares[p])*px)+receivable[p]
            locked=held[p]&(~expired[p]|~m.sell[i])
            acceptable=sum(m.buy[i,j] and not locked[j] for j in choice)
            share=acceptable/k if k and choice else 0.
            sellvar=.0003+(.001 if date<'2023-08-28' else .0005)+(.00002 if date<'2022-04-29' else .00001)
            buyvar=.0003+(.00002 if date<'2022-04-29' else .00001)
            avail=cash[p]+np.nansum(pos[p,expired[p]&m.sell[i]]*px[expired[p]&m.sell[i]])*(1-sellvar)
            investable=min((avail+np.nansum(pos[p,locked]*px[locked]))/(1+buyvar*share),avail/(max(share,1e-12)*(1+buyvar)))
            delta=defaultdict(lambda:np.zeros(10)); target={};unpriced=0.
            for phase,j in zip(*np.where(expired)):delta[j][phase]-=pos[phase,j]
            for j in choice:
                target[j]=1/k
                goals.append((date,DAYS[i-1],p,m.symbols[j],1/k,investable/k))
                if locked[j]:
                    delta[j][p]=0.
                    continue
                if not np.isfinite(px[j]) or px[j]<=0:
                    assert not held[:,j].any() and not m.buy[i,j]
                    unpriced+=investable/k
                    orders.append((date,i,p,m.symbols[j],np.nan,np.nan,0.,0.,0.,np.nan,0.,False,False,np.nan,0.,0.,0.))
                    continue
                delta[j][p]+=investable/k/px[j]
            keys=list(delta)
            before={j:v.copy() for j,v in delta.items()}
            # Reduce buys only if feedback from legal lots, blocked sales or fees exhausts that sleeve.
            for attempt in range(80):
                fills={};after=cash.copy()
                for j in keys:
                    f=split_order(delta[j],pos[:,j].sum(),px[j],date,m.buy[i,j],m.sell[i,j],m.star[j])
                    flow,ext,components,phasefee=f
                    fills[j]=(flow,ext,components,phasefee)
                    after-=flow*px[j]+phasefee
                bad=after < -1e-7
                if not bad.any():break
                for phase in np.flatnonzero(bad):
                    spend=sum(max(0,v[phase])*px[j] for j,v in delta.items())
                    if spend<=0:raise Gap('unfunded minimum fee on residual sale')
                    if attempt>=3:
                        candidates=[j for j in keys if delta[j][phase]>0 and fills[j][0][phase]>0]
                        if candidates:
                            j=max(candidates,key=lambda k:(fills[k][0][phase]*px[k],m.symbols[k]))
                            lot=1 if m.star[j] else 100
                            unit=lot*max(1,int(np.ceil((-after[phase]+5.)/(lot*px[j]))))
                            delta[j][phase]=max(0.,min(delta[j][phase],fills[j][0][phase])-unit)
                            continue
                    scale=max(0.,1+(after[phase]-5.)/spend)
                    for v in delta.values():
                        if v[phase]>0:v[phase]*=scale
            else:raise ArithmeticError(('cash feedback failed to converge',date,arm,capital,after.tolist()))
            cash=after;fee=filled=buys=sells=lotloss=0.;planned=blocked=unpriced
            for j,(flow,ext,fees,phasefees) in fills.items():
                original=before[j];net=original.sum();ex=ext.sum();planned+=abs(net)*px[j]
                cashblocked=abs(net)*px[j] if not (m.buy[i,j] if net>=0 else m.sell[i,j]) else 0.
                blocked+=cashblocked
                lotloss+=abs(delta[j].sum()-ex)*px[j] if not cashblocked else 0.
                filled+=abs(ex)*px[j];fee+=fees.sum();buys+=max(0,ex)*px[j];sells+=max(0,-ex)*px[j]
                for phase in np.flatnonzero((abs(original)+abs(flow))>1e-12):
                    orders.append((date,i,phase,m.symbols[j],px[j],original[phase],flow[phase],ext[phase],phasefees[phase],net,ex,bool(m.buy[i,j]),bool(m.sell[i,j]),delta[j][phase],*(fees if phase==np.flatnonzero((abs(original)+abs(flow))>1e-12)[0] else [0.,0.,0.])))
                pos[:,j]+=flow
                if j in target and not locked[j] and pos[p,j]>1e-7:due[p,j]=i+10
            pos[abs(pos)<1e-12]=0
            assert pos.min()>=-1e-7 and cash.min()>=-1e-6,(date,arm,capital,pos.min(),cash.min(),[(m.symbols[j],pos[:,j].tolist(),before[j].tolist(),delta[j].tolist(),fills[j][0].tolist()) for j in keys if pos[:,j].min() < -1e-7])
            assert np.array_equal(pos,np.rint(pos))
            for j,val in claims.pop(i,[]):
                cash+=val;receivable-=val
                actionslog.append((date,m.symbols[j],'cash_payment',0.,val.sum()))
            for j in recdates.get(i,[]): record[i,j]=pos[:,j].copy()
            idx=np.flatnonzero((pos+pending_shares).sum(axis=0)>1e-7)
            if not np.isfinite(mark[idx]).all():raise Gap('closing valuation missing')
            stock=(pos+pending_shares)[:,idx]*mark[idx]
            nav=cash.sum()+stock.sum()+receivable.sum();assert nav>0
            if pool=='300' and capital==5000000 and arm in ('A','B'):
                for j,v in zip(idx,stock.sum(axis=0)):holdings.append((date,m.symbols[j],pos[:,j].sum(),pending_shares[:,j].sum(),v))
            daily.append((date,nav,cash.sum(),receivable.sum(),stock.sum(),len(idx),fee,buys,sells,planned,filled,blocked,lotloss,nav-oldnav+fee))
            oldnav=nav
        status='complete'
    except Gap as gap:
        status=f'{date} {gap}'
    path=OUT/'books'/pool/arm/str(capital)/str(seg);path.mkdir(parents=True,exist_ok=True)
    for name,rows,columns in [('daily',daily,'date nav cash receivable stock_value positions fee buy sell planned filled blocked lot_residual gross_pnl'),('orders',orders,'date day phase instrument open desired_shares flow_shares external_shares fee planned_broker_shares executed_broker_shares can_buy can_sell after_cash_feedback_shares commission transfer stamp'),('targets',goals,'date signal_date phase instrument weight planned_target_cny'),('actions',actionslog,'date instrument event shares value_or_shares')]:
        frame=pd.DataFrame(rows,columns=columns.split())
        frame[frame.date.isin([r[0] for r in daily])].to_parquet(path/(name+'.parquet'),index=False,compression='zstd')
    if holdings:pd.DataFrame(holdings,columns='date instrument shares pending_shares stock_value'.split()).to_parquet(path/'holdings.parquet',index=False,compression='zstd')
    (path/'status.json').write_text(json.dumps(dict(pool=pool,arm=arm,capital=capital,seg=seg,days=len(daily),expected_days=int(b-a+1),status=status,last=daily[-1][0] if daily else None)))
    print(pool,arm,capital,seg,len(daily),status,flush=True)
def tests():
    assert lots(199.9,0,True)==0 and lots(201.9,0,True)==201 and lots(199,0,False)==100
    assert lots(-37,37,False)==-37 and lots(-37,100,False)==0
    assert charges(1000,'2022-04-28',False)==(5,.02,1)
    assert charges(1000,'2023-08-28',False)==(5,.01,.5)
    d=np.array([131.,-63.]);q,ext,fee,_=split_order(d,75,10,'2021-01-20',True,True,False)
    np.testing.assert_array_equal(q,[63.,-63.]);assert ext.sum()==0 and fee.sum()==0
    assert split_order(np.array([300.]),0,10,'2021-01-20',False,True,False)[1][0]==0
if __name__=='__main__':
    tests();pool=sys.argv[1];m=Market(pool)
    scores=pd.read_parquet(OUT/f'scores_{pool}.parquet')
    arms=list(ARMS) if pool=='300' else ['transfer_A','transfer_B','A','B']
    if len(sys.argv)>2: arms=[sys.argv[2]]
    for arm in arms:
        for capital in ([5000000,2000000,20000000] if pool=='300' and arm in ['A','B'] else [5000000]):
            for seg in range(1,len(SEG[pool])+1):replay(m,scores,arm,capital,seg,pool)
