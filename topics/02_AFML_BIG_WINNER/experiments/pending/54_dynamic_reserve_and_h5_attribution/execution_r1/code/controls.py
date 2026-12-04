from concurrent.futures import ProcessPoolExecutor
from multiprocessing import get_context
from env54 import *

def check(task):
    name, ph = task
    book = historical_book(CTX, CFG, name, ph)
    for i in range(A, B+1):
        book.step(i)
    rows = []
    for k in ("daily","parking_requests","parking_deposits","parking_locks","parking_balances",
              "sleeves","custody","orders","flows","actions","budgets","selections"):
        old = read(name,ph,k)
        log = book.log if k=="daily" or k.startswith("parking") else book.stock.log
        new = pd.DataFrame(log[k],columns=old.columns)
        pd.testing.assert_frame_equal(old,new,check_dtype=False,check_exact=False,rtol=0,atol=1e-8)
        rows.append(dict(arm=name,phase=ph,table=k,rows=len(old),passed=True))
    print(name,ph,"original account reconciled",flush=True)
    return rows

if __name__=="__main__":
    CTX=rt.engine.context()
    with ProcessPoolExecutor(4,mp_context=get_context("fork")) as pool:
        rows = [r for group in pool.map(check,[(n,p) for n in ("P_LEG","P_SLEEVE") for p in (0,1)]) for r in group]
    csv("control_parity",rows)
