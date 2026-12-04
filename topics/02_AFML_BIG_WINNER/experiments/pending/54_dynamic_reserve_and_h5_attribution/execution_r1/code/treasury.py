"""Dynamic free-reserve ETF ledger using the signed EP52 order and dated distribution contracts."""
from env54 import *
from funds52 import FundBook, FundMarket
from fund54 import FundDividends, mark_free_pool

class Treasury:
    def __init__(self,code):
        self.code=code
        self.market=FundMarket(DAYS[A-1:B+1],(code,))
        self.money=0; self.units={code:0}; self.orders=[]
        self.div=FundDividends(); self.gross=(0,0); self.last_unit_weights=(0,0)
        self.daily=[];self.events=[]

    def settle(self,i,prior_owners,day,request,terminal):
        date=str(DAYS[i].date());code=self.code;key=lambda ex:(code,ex)
        before=self.money;start=len(self.orders);old_receivable=self.div.outstanding()
        deposited=tuple(day.deposited.get(k,0) for k in LEGS) if day else (0,0)
        refunds=sum(x.cents for x in day.assigned) if day else 0
        self.gross=tuple(x+y for x,y in zip(self.gross,deposited))
        self.money+=sum(deposited)-refunds
        assert self.money>=0
        ev=[x for x in self.market.events.get(date,()) if x[1]==code]
        paid=(0,0);earned=(0,0)
        for kind,_,ex,rate in ev:
            if kind=="ex":
                earned=self.div.accrue(key(ex),rate)
                self.events.append((i,code,ex,kind,self.div.records[key(ex)].units,*earned,self.div.records[key(ex)].source))
        if not terminal:
            if request<0 and -request>refunds:
                FundBook.trade(self,i,date,code,"sell",max(0,-request-refunds-self.money))
            elif sum(deposited)>0:
                FundBook.trade(self,i,date,code,"buy",self.money)
            for kind,_,ex,_ in ev:
                if kind=="pay":
                    paid=self.div.pay(key(ex));self.money+=sum(paid)
                    self.events.append((i,code,ex,kind,self.div.records[key(ex)].units,*paid,self.div.records[key(ex)].source))
        mark=self.market.quotes[code,date][0 if terminal else 1]
        units=self.units[code];value=cents(units*mark)
        rec=self.div.outstanding()
        net=self.money+sum(rec)+value
        basis=tuple(max(0,x-y) for x,y in zip(prior_owners,old_receivable))
        residual=value if not sum(basis) and units else 0
        owners,sources=mark_free_pool(net,basis,self.gross,receivables=rec,cash_from_dividends=paid,
            residual_unit_nav=residual,residual_unit_owners=self.last_unit_weights)
        assert sum(owners)==net
        if units and sum(basis): self.last_unit_weights=basis
        if not terminal:
            for kind,_,ex,rate in ev:
                if kind=="record":
                    self.div.record(key(ex),units,self.last_unit_weights,self.gross)
                    record=self.div.records[key(ex)]
                    self.events.append((i,code,ex,kind,units,*record.weights,record.source))
        orders=self.orders[start:]
        spent=sum((1 if side=="buy" else -1)*cents(price*qty)+fee for _,_,side,price,req,qty,fee,vol in orders)
        assert self.money==before+sum(deposited)-refunds+sum(paid)-spent
        self.daily.append(dict(i=i,code=code,mark=mark,units=units,reserve_cash=self.money/100,fund_claims=sum(rec)/100,
            fund_value=value/100,ridge_cents=owners[0],h5_cents=owners[1],fee_cents=sum(x[6] for x in orders),
            requested_cents=request,assigned_cents=refunds,deposited_cents=sum(deposited),unliquidated_cents=max(-request-refunds,0),
            paid_cents=sum(paid),earned_cents=sum(earned),min_fees=sum(x[6]==500 for x in orders),
            trades=sum(x[5]>0 for x in orders),plan=sum(x[3]*x[4] for x in orders),matched=sum(x[3]*x[5] for x in orders),
            common_basis=sources["common"],residual_basis=sources["residual"],gross_ridge=self.gross[0],gross_h5=self.gross[1]))
        return owners

    def frames(self):
        return {"treasury":pd.DataFrame(self.daily),
                "treasury_orders":pd.DataFrame(self.orders,columns="i code side price requested filled fee_cents volume_shares".split()),
                "treasury_events":pd.DataFrame(self.events,columns="i code ex_date event record_units ridge h5 owner_basis".split())}
