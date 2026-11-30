"""Count C-FAST input coverage and signal triggers, without simulating an account."""
from pathlib import Path
import numpy as np
import pandas as pd

HERE = Path(__file__).resolve().parent
SOURCE = next(HERE.parents[3].glob('36_*/private'))

def read(name):
    return pd.read_parquet(SOURCE / (name + '.parquet'))

def main():
    members = read('daily_members')
    money, volume, opening = (read(k).loc[members.index, members.columns]
                              for k in ['money', 'volume', 'opening_trade_status_v2'])
    assert members.notna().all().all() and members.index.is_unique and members.columns.is_unique
    events = read('suspensions/daily')
    events['date'] = pd.to_datetime(events.trade_date)
    events['instrument'] = events.ts_code.str[-2:] + events.ts_code.str[:6]
    def flags(mask):
        counts = events.loc[mask].groupby(['date', 'instrument']).size().unstack()
        return counts.reindex(index=members.index, columns=members.columns).gt(0)
    full = flags(events.suspend_type.eq('S') & events.suspend_timing.isna())
    ambiguous = flags(events.suspend_type.ne('S') | events.suspend_timing.notna())
    zero = members & money.isna() & full & ~ambiguous & opening.eq(0) & (volume.isna() | volume.eq(0))
    observed = members & np.isfinite(money) & money.ge(0)
    unknown = members & ~(observed | zero)
    valid = members.sum(axis=1).eq(300) & ((observed & money.gt(0)).sum(axis=1) >= 285)
    valid &= ~((money.lt(0) | np.isinf(money)) & members).any(axis=1)
    total = money.mask(zero, 0).where(members).sum(axis=1, min_count=1)
    market = read('market').close.reindex(total.index)
    base = market.pct_change(60, fill_method=None).lt(0) & market.shift().pct_change(5, fill_method=None).lt(0) & market.diff().gt(0)
    daily = pd.DataFrame({'members': members.sum(axis=1), 'positive': (members & money.gt(0)).sum(axis=1),
                          'money_missing': (members & money.isna()).sum(axis=1), 'suspension_zero': zero.sum(axis=1),
                          'unknown_members': unknown.sum(axis=1), 'partial_sum': total.where(valid)})
    for arm, amounts in [('all_finite', total.where(valid & daily.money_missing.eq(0))),
                         ('observed_95', total.where(valid)), ('fully_explained', total.where(valid & daily.unknown_members.eq(0)))]:
        prior = amounts.shift(1).rolling(20, min_periods=20).median()
        daily[arm + '_window'] = amounts.notna() & prior.notna()
        daily[arm + '_trigger'] = base & amounts.gt(prior)
    daily.loc['2021-01-01':'2026-10-12'].to_csv(HERE / 'turnover_inputs.csv')
    report = daily.loc['2021-01-01':'2026-10-12']
    print(report.filter(like='_trigger').groupby(report.index.year).sum())
    print(len(report), report.money_missing.gt(0).sum(), report[['money_missing','suspension_zero','unknown_members']].sum().to_dict(), report.unknown_members.gt(0).sum())
if __name__ == '__main__':
    main()
