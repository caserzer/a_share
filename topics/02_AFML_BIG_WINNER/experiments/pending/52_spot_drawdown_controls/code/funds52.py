"""Self-funded exchange-traded spot fund sleeve with dated distributions and transfers."""
from collections import defaultdict
from decimal import Decimal, ROUND_HALF_UP
import gzip
import json
import math

import pandas as pd
import numpy as np

import runtime52 as rt


def cents(x):
    return int((Decimal(str(x))*100).quantize(Decimal("1"),rounding=ROUND_HALF_UP))


def fee(notional_cents):
    return max(500,(notional_cents*3+5000)//10000) if notional_cents else 0


def raw(code,api):
    path=rt.ROOT/"sources/etf"/f"{code}_{api}.json.gz"
    obj=json.loads(gzip.decompress(path.read_bytes()))["data"]
    return pd.DataFrame(obj["items"],columns=obj["fields"])


class FundMarket:
    def __init__(self,days,codes):
        self.quotes={}
        self.events=defaultdict(list)
        self.coverage=[]
        for code in codes:
            q=raw(code,"fund_daily").set_index("trade_date",verify_integrity=True).sort_index()
            adj=raw(code,"fund_adj").set_index("trade_date",verify_integrity=True).sort_index()
            dates=days.strftime("%Y%m%d")
            q=q.loc[dates].copy()
            q["factor"]=adj.loc[dates,"adj_factor"]
            assert q[["open","close","vol","factor"]].notna().all().all()
            assert q[["open","close","factor"]].gt(0).all().all() and q.vol.ge(0).all()
            split=q.factor.div(q.factor.shift())
            jumps=set(q.index[(split-1).abs()>1e-8])
            div=raw(code,"fund_div")
            div=div[div.ex_date.isin(dates)&div.div_proc.eq("实施")]
            cols=["record_date","ex_date","pay_date","div_cash"]
            div=div.sort_values("ann_date").drop_duplicates(cols)
            assert div.ex_date.is_unique and jumps==set(div.ex_date)
            for v in div.itertuples():
                assert v.ann_date<=v.record_date<v.ex_date<=v.pay_date and v.div_cash>0
                prev=q.close.shift().loc[v.ex_date]
                assert abs(split.loc[v.ex_date]-prev/(prev-v.div_cash))<.0005
                rec,ex,pay=(pd.Timestamp(x).strftime("%Y-%m-%d") for x in (v.record_date,v.ex_date,v.pay_date))
                self.events[rec].append(("record",code,ex,float(v.div_cash)))
                self.events[ex].append(("ex",code,ex,float(v.div_cash)))
                self.events[pay].append(("pay",code,ex,float(v.div_cash)))
            q.index=days
            for d,v in q.iterrows():
                self.quotes[code,str(d.date())]=(v.open,v.close,int(round(v.vol*100)))
            self.coverage.append(dict(code=code,days=len(q),distribution_events=len(div),
                                      explained_factor_changes=len(jumps),zero_volume_days=int(q.vol.eq(0).sum())))


class FundBook(rt.engine.Book):
    def __init__(self,ctx,market,name,phase):
        self.cfg=rt.spec(name)
        super().__init__(ctx,"C_2step_proxy",phase,24,"drift",None,reserve=1000000)
        self.reserve=0  # Treasury has its own settlement ledger.
        self.market=market
        self.weights=self.cfg.get("funds",{})
        self.units=dict.fromkeys(self.weights,0)
        self.money=100000000
        self.receivable={}
        self.entitlements={}
        self.pending_transfer=0
        self.prev_total=rt.CAP
        self.prev_defense=1000000.
        self.rows=[]
        self.orders=[]
        self.positions=[]
        self.cash_moves=[]
        self.events=[]

    def instruction(self):
        if not self.cfg.get("fund_band"):
            return
        desired=cents(.2*self.prev_total-self.prev_defense)
        weight=self.prev_defense/self.prev_total
        if self.pending_transfer and self.pending_transfer*desired<=0:
            self.pending_transfer=0
        if not self.pending_transfer and (weight<=.15 or weight>=.25):
            self.pending_transfer=desired

    def transfer(self,i):
        active=list(self.rotations(i))
        if not active or not self.pending_transfer:
            return 0
        if self.pending_transfer>0:
            cash=[max(0,math.floor(self.cash[p]*100+1e-7)) for p in active]
            total=min(sum(cash),self.pending_transfer)
            allocations=rt.engine.fc._v1()._allocate(total,cash)
            sign=1
        else:
            total=min(self.money,-self.pending_transfer)
            allocations=rt.engine.fc._v1()._allocate(total,[cents(self.initial[p]) for p in active])
            sign=-1
        for p,n in zip(active,allocations):
            if n:
                self.cash[p]-=sign*n/100
                self.log["transfers"].append((i,p,"withheld" if sign==1 else "released",n))
                self.cash_moves.append((i,p,sign*n))
        self.pending_transfer-=sign*total
        self.money+=sign*total
        return sign*total

    def trade(self,i,date,code,intent,budget):
        _,px,volume=self.market.quotes[code,date]
        unit=Decimal(str(px))
        lot_cash=unit*100*100
        if intent=="buy":
            # Plan accounts for broker fees before any real cash commitment.
            lots=int(Decimal(budget)/lot_cash)
            while lots and cents(unit*(lots*100))+fee(cents(unit*(lots*100)))>budget:
                lots-=1
        else:
            lots=min(self.units[code]//100,math.ceil(Decimal(budget)/lot_cash))
        requested=100*lots
        filled=min(requested,100*(volume//100))
        principal=cents(unit*filled)
        commission=fee(principal)
        sign=1 if intent=="buy" else -1
        if requested:
            self.orders.append((i,code,intent,px,requested,filled,commission,volume))
        self.money-=sign*principal+commission
        self.units[code]+=sign*filled
        assert self.money>=0 and self.units[code]>=0

    def step(self,i):
        date=str(rt.engine.parent.DAYS[i].date())
        terminal=i==self.b
        before=self.money
        requested_at_open=self.pending_transfer
        moved=0
        start=len(self.orders)
        paid=earned=0
        if not terminal:
            self.instruction()
            requested_at_open=self.pending_transfer
            moved=self.transfer(i)
        super().step(i)
        today=[e for e in self.market.events.get(date,[]) if e[1] in self.units]
        for kind,code,ex,amount in today:
            if kind=="ex":
                cash=cents(Decimal(str(amount))*self.entitlements[code,ex])
                self.receivable[code,ex]=cash
                self.events.append((i,code,kind,ex,self.entitlements[code,ex],cash))
                earned+=cash
        if not terminal:
            opening=self.money
            if self.pending_transfer<0 and self.weights:
                required=max(0,-self.pending_transfer-self.money)
                for code,w in self.weights.items():
                    self.trade(i,date,code,"sell",int(round(required*w)))
            elif i==self.a or moved>0:
                for code,w in self.weights.items():
                    self.trade(i,date,code,"buy",min(self.money,int(round(opening*w))))
            for kind,code,ex,amount in today:
                if kind=="record":
                    self.entitlements[code,ex]=self.units[code]
                    self.events.append((i,code,kind,ex,self.units[code],0))
                if kind=="pay":
                    cash=self.receivable.pop((code,ex))
                    self.money+=cash
                    paid+=cash
                    self.events.append((i,code,kind,ex,self.entitlements[code,ex],cash))
        value=0.
        for code,qty in self.units.items():
            quote=self.market.quotes[code,date]
            mark=quote[0] if terminal else quote[1]
            self.positions.append((i,code,qty,mark))
            value+=qty*mark
        orders=self.orders[start:]
        net_spent=sum((1 if side=="buy" else -1)*cents(Decimal(str(px))*q)+f
                      for _,_,side,px,_,q,f,_ in orders)
        assert self.money==before+moved+paid-net_spent
        fees=sum(row[6] for row in orders)
        self.prev_defense=(self.money+sum(self.receivable.values()))/100+value
        self.prev_total=self.prev_defense+self.log["daily"][-1][2]
        self.rows.append((i,self.money/100,sum(self.receivable.values())/100,value,moved,
             requested_at_open,self.pending_transfer,earned,paid,fees,sum(x[6]==500 for x in orders),
             sum(x[5]>0 for x in orders),sum(x[3]*x[4] for x in orders),sum(x[3]*x[5] for x in orders)))

    def supplement(self,frames):
        ledger=pd.DataFrame(self.rows,columns=("i reserve_cash fund_claims fund_value to_fund_cents "
            "requested_cents remaining_cents earned_cents paid_cents fee_cents min_fees trades plan matched").split())
        frames["treasury"]=ledger
        frames["treasury_orders"]=pd.DataFrame(self.orders,columns="i code side price requested filled fee_cents volume_shares".split())
        frames["treasury_positions"]=pd.DataFrame(self.positions,columns="i code units mark".split())
        frames["treasury_transfers"]=pd.DataFrame(self.cash_moves,columns="i p to_fund_cents".split())
        frames["treasury_events"]=pd.DataFrame(self.events,columns="i code event ex_date record_units cents".split())
        d=frames["daily"].copy()
        frames["stock_daily"]=frames["daily"]
        d["cash"]+=ledger.reserve_cash
        d["receivable"]+=ledger.fund_claims
        d["etf_value"]=ledger.fund_value
        d["nav"]+=ledger.reserve_cash+ledger.fund_claims+ledger.fund_value
        d["fee"]+=ledger.fee_cents/100
        d["min_triggers"]+=ledger.min_fees
        for k in ("trades","plan","matched"):
            d[k]+=ledger[k]
        np.testing.assert_allclose(d.nav,d.cash+d.receivable+d.stock_value+d.etf_value,atol=1e-6,rtol=0)
        moves=frames["treasury_transfers"].groupby("i").to_fund_cents.sum().reindex(ledger.i,fill_value=0)
        np.testing.assert_array_equal(moves,ledger.to_fund_cents)
        frames["daily"]=d
