"""Reconstruct continuing reserve instructions from the frozen rule and dated treasury journal."""

from shared53 import CFG, OUT, csv, old, read, rt
import numpy as np
import pandas as pd


def main():
    rows = []
    counts = []
    for n in CFG["forward"]["band_event_controls"]:
        for ph in (0, 1):
            src = old(n, ph)
            cont = OUT / "continuous" / f"p{ph}" / n
            end = int(read(cont, "daily").i.min())
            before = read(src, "treasury")
            t = pd.concat(
                [before[before.i < end], read(cont, "treasury")], ignore_index=True
            )
            ix = rt.engine.parent.DAYS
            remaining = 0
            issued = None
            events = {}
            for x in t.itertuples():
                request = int(x.requested_cents)
                if request and (
                    not remaining or np.sign(request) != np.sign(remaining)
                ):
                    issued = x.i
                    events[issued] = dict(
                        arm=n,
                        phase=ph,
                        issue_date=str(ix[x.i].date()),
                        request_cents=request,
                        transfer_days=0,
                        actual_cents=0,
                        last_move=None,
                    )
                if x.to_fund_cents:
                    assert issued is not None
                    events[issued]["transfer_days"] += 1
                    events[issued]["actual_cents"] += int(x.to_fund_cents)
                    events[issued]["last_move"] = str(ix[x.i].date())
                remaining = int(x.remaining_cents)
                if remaining == 0:
                    issued = None
            rows.extend(events.values())
            counts.append(
                dict(
                    arm=n,
                    phase=ph,
                    from_date=str(ix[t.i.min()].date()),
                    through_date=str(ix[t.i.max()].date()),
                    historical_events=len(events),
                    post_safe_events=sum(k >= end for k in events),
                    prospective_events=None,
                    prospective_sessions=0,
                )
            )
    csv("continuous_band_events", rows)
    csv("continuous_band_counts", counts)


if __name__ == "__main__":
    main()
