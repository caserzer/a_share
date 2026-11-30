"""Common complete-month contrasts. Resample paired returns within contiguous segments."""
import json
from pathlib import Path

import numpy as np
import pandas as pd

ROOT = Path(__file__).resolve().parents[1]
SUMMARY = ROOT / 'outputs/account_summary'
OUT = ROOT / 'outputs/inference'
KEY = ['family', 'pool', 'signal_h', 'hold', 'seats', 'fee_scheme']
CONFIG = json.loads((ROOT / 'config.json').read_text())
PRIMARY = CONFIG['primary']
ARMS = ['state', 'rolling', 'random', 'static', 'fixed_all', 'full']


def stats(panel, with_interval=False):
    """All paired months have equal weight. No draw crosses a gap or a segment."""
    by_segment = [g for _, g in panel.groupby('segment', sort=True)]
    excluded = [g.nlargest(3, 'diff_bp').index for g in by_segment]
    kept = panel.drop(index=np.concatenate(excluded))
    answer = dict(months=len(panel), net_bp=panel.diff_bp.mean(),
                  best3_removed_bp=kept.diff_bp.mean(), months_after_trim=len(kept),
                  positive_months=int(panel.diff_bp.gt(0).sum()),
                  segments_observed=len(by_segment),
                  all_observed_segments_positive=all(g.diff_bp.mean() > 0 for g in by_segment))
    if not with_interval:
        return answer
    opts = CONFIG['bootstrap']
    rng = np.random.default_rng(opts['seed'])
    total = np.zeros(opts['draws'])
    for g in by_segment:
        v = g.diff_bp.to_numpy()
        month_ord = pd.PeriodIndex(g.month, freq='M').asi8
        for run in np.split(v, np.flatnonzero(np.diff(month_ord) != 1) + 1):
            width = opts['block_complete_months']
            if len(run) < width:
                # The registered block does not exist in this contiguous run.
                return dict(answer, interval_status='insufficient_consecutive_months')
            shape = (opts['draws'], (len(run) + width - 1) // width)
            start = rng.integers(len(run) - width + 1, size=shape)
            offsets = (start[:, :, None] + np.arange(width)).reshape(opts['draws'], -1)
            total += run[offsets[:, :len(run)]].sum(axis=1)
    lo, hi = np.percentile(total / len(panel), [2.5, 97.5])
    return dict(answer, lo_bp=lo, hi_bp=hi, interval_status='computed')


def infer():
    monthly = pd.read_csv(SUMMARY / 'monthly.csv', dtype={'pool': str, 'segment': str, 'month': str})
    if monthly.duplicated(KEY + ['segment', 'month', 'arm']).any():
        raise ValueError("The account-month table contains duplicate observations.")
    # The separate paper-year account overlaps the historical segments.
    monthly = monthly.loc[monthly.segment != '2025']
    rows, pairs, removed = [], [], []
    for keys, g in monthly[monthly.arm.isin(ARMS)].groupby(KEY):
        rec = dict(zip(KEY, keys))
        p = g.pivot(index=['segment', 'month'], columns='arm', values='net').sort_index()
        contrasts = [('state', 'rolling'), ('state', 'random')]
        contrasts += [(arm, 'static') for arm in ARMS if arm != 'static']
        for arm, base in contrasts:
            if arm not in p or base not in p:
                continue
            d = p[[arm, base]].dropna().reset_index()
            if d.empty:
                continue
            d['diff_bp'] = (d[arm] - d[base]) * 10000
            meta = dict(rec, arm=arm, baseline=base)
            pairs.append(d.rename(columns={arm: 'arm_net', base: 'base_net'}).assign(**meta))
            for seg, sub in [('all', d), *d.groupby('segment')]:
                # Intervals on state-vs-rolling in the main four cells and paper check;
                # other contrasts describe allocation, costs and random-window effects.
                main = rec['fee_scheme'] in ('project', 'paper') and arm == 'state' and base in ('rolling','random')
                rows.append(dict(meta, segment=seg, **stats(sub, main)))
                if seg != 'all':
                    removed.append(sub.nlargest(3, 'diff_bp')[['segment','month','diff_bp']].assign(**meta))
    OUT.mkdir(parents=True, exist_ok=True)
    summary = pd.DataFrame(rows)
    summary.to_csv(OUT / 'contrasts.csv', index=False)
    pd.concat(pairs, ignore_index=True).to_parquet(OUT / 'paired_months.parquet', index=False)
    pd.concat(removed, ignore_index=True).to_csv(OUT / 'removed_best_months.csv', index=False)
    main = summary.loc[(summary[list(PRIMARY)] == pd.Series(PRIMARY)).all(axis=1)].copy()
    if set(main.segment) != {'1', '2', 'all'}:
        raise ValueError(f'Incomplete primary assessment: {list(main.segment)}')
    passes = bool(main.loc[main.segment!='all','net_bp'].gt(0).all() and main.loc[main.segment=='all','lo_bp'].iloc[0] > 0)
    main['historical_increment_candidate'] = passes
    main.to_csv(OUT / 'primary.csv', index=False)
    print(main.to_string(index=False))


if __name__ == '__main__':
    infer()
