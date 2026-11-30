"""Reprice fills at observed full-session VWAP. Retain the original opening limit flags."""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd

from account44 import FEE, ROOT, SEG300, kernel, market, run_book, target_grid
from core42 import monthly

SOURCE = next(ROOT.parent.glob('36_*/private'))
OUT = ROOT/'outputs/daily_vwap'


def set_vwap(m):
    def field(key):
        return pd.read_parquet(SOURCE/(key+'.parquet')).reindex(index=m.days, columns=m.symbols).to_numpy()
    money, volume = field('money'), field('volume')
    with np.errstate(divide='ignore', invalid='ignore'):
        raw = money / volume
        adjusted = raw * field('qfq_open') / field('open')
    # Half a cent allows for reporting the high/low to the nearest tick.
    valid = (np.isfinite(adjusted) & (adjusted>0) & (volume>0)
             & (raw>=field('low')-.005) & (raw<=field('high')+.005))
    op, _, buy, sell, actions = m.planes
    # Corporate-action conversions are handled by the inherited account. Use its
    # prescribed conversion mark on the predecessor if no observed stock VWAP exists.
    conversion = np.zeros(op.shape, bool)
    for old, _, first in np.asarray(actions).reshape(-1,3):
        conversion[first:,old] = np.isfinite(op[first:,old]) & sell[first:,old]
    # Unavailable VWAP blocks transactions. A prior strict mark is retained only
    # for marking a position, or for the documented conversion transaction.
    m.planes[0] = np.ascontiguousarray(np.where(valid, adjusted, op))
    m.planes[2] = np.ascontiguousarray(buy & valid)
    m.planes[3] = np.ascontiguousarray(sell & (valid | conversion))
    stamp = pd.DataFrame(dict(date=m.days, original_buy=buy.sum(1), original_sell=sell.sum(1),
                        vwap_buy=m.planes[2].sum(1), vwap_sell=m.planes[3].sum(1),
                        mark_only=((buy|sell)&~valid&~conversion).sum(1),
                        valid_vwap=valid.sum(1), conversion_marks=(~valid&conversion).sum(1)))
    OUT.mkdir(parents=True, exist_ok=True)
    stamp.to_csv(OUT/'price_coverage.csv', index=False)


def run(family):
    m = market(False)
    fn = kernel()
    set_vwap(m)
    h, seats = (10,'D10') if family=='r78' else (5,'Top10')
    fees = ['project'] if family=='r78' else ['paper','project']
    scores = pd.read_parquet(ROOT/f'outputs/signals/{family}/h{h}/300.parquet')
    rows, ds, ms = [], [], []
    for arm in ('static','rolling','state','random'):
        grid = target_grid(m,scores,arm,seats)
        for scheme in fees:
            for seg, span in enumerate(SEG300, 1):
                d, t, err = run_book(m,fn,grid,span,h,FEE[scheme])
                meta = dict(family=family, pool='300', hold=h, seats=seats, arm=arm, fee_scheme=scheme, segment=seg)
                rows.append(dict(meta, start=d.index[0], end=d.index[-1], net=d.nav.iloc[-1]-1,
                                 fees=d.fee.sum(), blocked_budget=d.blocked_budget.sum(), ledger_error=err))
                ds.append(d.reset_index().assign(**meta))
                ms.append(monthly(d,m.days).reset_index().assign(**meta))
                t.to_parquet(OUT/f'trades_{family}_{scheme}_{arm}_{seg}.parquet',compression='zstd',index=False)
    pd.DataFrame(rows).to_csv(OUT/f'segments_{family}.csv',index=False)
    pd.concat(ds).to_parquet(OUT/f'daily_{family}.parquet',index=False)
    pd.concat(ms).to_csv(OUT/f'monthly_{family}.csv',index=False)


if __name__=='__main__':
    parser=argparse.ArgumentParser()
    parser.add_argument('family',choices=['r78','alpha101','check_prices'])
    family=parser.parse_args().family
    if family=='check_prices':
        set_vwap(market(False))
    else:
        run(family)
