"""Same-state selection differences, paired price paths and reconciled role P&L."""

import numpy as np
import pandas as pd
from account48 import RESULT, F0, DAYS, Market, SEG
from paths47 import PRIVATE

CAP = 20000000


def pnl(p, m, days, seg, arm):
    h = pd.read_parquet(p / "holdings.parquet")
    alloc = pd.read_parquet(p / "allocations.parquet")
    act = pd.read_parquet(p / "actions.parquet")
    d = pd.read_parquet(p / "daily.parquet").set_index("i")
    h["qty"] = h.shares + h.pending
    h["end_value"] = h.qty * h.mark
    key = ["i", "phase", "j"]
    previous = h[key + ["role", "end_value"]].rename(
        columns={"role": "old_role", "end_value": "previous"}
    )
    previous["i"] += 1
    previous = previous[previous.i <= days[-1]]
    w = h[key + ["qty", "end_value", "role"]].merge(
        previous, on=key, how="outer", validate="1:1"
    )
    w = w.merge(alloc[key + ["flow", "fee"]], on=key, how="outer", validate="1:1")
    credits = (
        act[act.kind == "cash_entitlement"]
        .groupby(key)
        .amount.sum()
        .rename("entitlement")
    )
    w = w.merge(credits.reset_index(), on=key, how="outer", validate="1:1")
    for col in ["qty", "end_value", "previous", "flow", "fee", "entitlement"]:
        w[col] = w[col].fillna(0)
    w["open"] = m.op[w.i, w.j]

    def value(q):
        result = (q * w.open).where(q.ne(0), 0)
        assert result.notna().all()
        return result

    overnight = value(w.qty - w.flow) - w.previous
    intraday = w.end_value - value(w.qty)
    old = w.old_role.fillna(w.role).fillna("ridge_core")
    new = w.role.fillna(w.old_role).fillna("ridge_core")
    # Cash entitlement belongs to holders of record; recover the previous classification there.
    ent_role = old.copy()
    hist = h.set_index(key).role
    for idx in w.index[w.entitlement.ne(0)]:
        day, j, ph = w.loc[idx, ["i", "j", "phase"]].astype(int)
        recs = [
            rec
            for sym, rec, div, *_ in m.actions[day]
            if sym == j and div and (rec, ph, j) in hist.index
        ]
        if recs:
            owner_roles = {hist.loc[(rec, ph, j)] for rec in recs}
            assert len(owner_roles) == 1
            ent_role.at[idx] = owner_roles.pop()
    records = []
    for role, value_col, type_col in [
        (old, overnight, "gross"),
        (new, intraday, "gross"),
        (ent_role, w.entitlement, "gross"),
        (new.where(w.flow >= 0, old), w.fee, "fee"),
        (new, w.end_value, "capital_days"),
    ]:
        records.append(
            pd.DataFrame(dict(i=w.i, role=role, amount=value_col))
            .groupby(["i", "role"])
            .amount.sum()
            .rename(type_col)
        )
    panel = (
        pd.concat(records[:3])
        .groupby(level=[0, 1])
        .sum()
        .rename("gross")
        .to_frame()
        .join(records[3], how="outer")
        .join(records[4], how="outer")
        .fillna(0)
    )
    panel["net"] = panel.gross - panel.fee
    delta = d.nav.diff()
    delta.iloc[0] = d.nav.iloc[0] - CAP
    np.testing.assert_allclose(
        panel.groupby("i").net.sum().reindex(days, fill_value=0),
        delta,
        atol=0.00005,
        rtol=0,
    )
    return panel.reset_index().assign(segment=seg, arm=arm)


def run():
    m = Market("300")
    u = pd.read_parquet(F0 / "universe.parquet")
    u["j"] = m.symbols.get_indexer(u.instrument)
    op = pd.read_parquet(PRIVATE / "qfq_open.parquet").where(
        pd.read_parquet(PRIVATE / "opening_trade_status_v2.parquet").eq(1)
    )
    assert list(op.columns) == list(m.symbols)
    op = op.to_numpy()
    allp = []
    sw = []
    paths = []
    rep = []
    roles = []
    for seg, (start, end) in enumerate(SEG["300"], 1):
        a, b = DAYS.get_indexer(pd.to_datetime([start, end]))
        days = np.arange(a, b + 1)
        v = u[u.entry_idx.between(a, b - 10)].copy().rename(columns={"entry_idx": "i"})
        prices = [op[v.i + k, v.j] for k in [0, 5, 10]]
        valid = np.isfinite(np.prod(prices, axis=0))
        for k in range(2):
            ret = np.where(valid, prices[k + 1] / prices[k] - 1, np.nan)
            v["gross" + str(k)] = ret
            v["excess" + str(k)] = ret - v.groupby("i")["gross" + str(k)].transform(
                "mean"
            )
        v = v[["i", "j", "q", "r", "stratum", "gross0", "gross1", "excess0", "excess1"]]
        for arm in ["B", "B_unfilt"]:
            p = RESULT / "books" / arm / str(CAP) / str(seg)
            allp.append(pnl(p, m, days, seg, arm))
            goals = pd.read_parquet(p / "targets.parquet").merge(
                v, on=["i", "j"], how="left", validate="1:1"
            )
            goals["segment"] = seg
            goals["arm"] = arm
            roles.append(goals)
        p = RESULT / "books/B" / str(CAP) / str(seg)
        switches = pd.read_parquet(p / "direct.parquet").merge(
            v, on=["i", "j"], how="left", validate="1:1"
        )
        switches["segment"] = seg
        switches["ridge_readmitted"] = switches.selected & switches.role.str.startswith(
            "ridge"
        )
        switches["reduction"] = np.maximum(0, switches.off_flow - switches.flow)
        switches["reduction_cny"] = switches.reduction * switches.price
        switches["ridge_goal_cny"] = 0.0
        gv = roles[-2].set_index(["i", "phase", "j"]).ideal
        for row in switches[switches.ridge_readmitted].itertuples():
            switches.loc[row.Index, "ridge_goal_cny"] = gv.loc[
                (row.i, row.phase, row.j)
            ]
        switches["no_external"] = switches.ext.eq(0)
        switches["no_external_plan_cny"] = np.where(
            switches.no_external, abs(switches.off_plan) * switches.price, 0.0
        )
        sw.append(switches)
        selections = pd.read_parquet(p / "direct_sets.parquet")
        selection = selections[
            (selections.role_off == "absent") & (selections.role_on != "absent")
        ].copy()
        reasons = (
            switches.groupby("i")
            .reason.apply(lambda x: "+".join(sorted(set(x))))
            .rename("causes")
        )
        selection = selection.join(reasons, on="i")
        assert selection.causes.notna().all()
        selection = selection.merge(
            v, on=["i", "j", "q", "r", "stratum"], how="left", validate="1:1"
        )
        selection["increment_cny"] = (
            selection.flow - selection.off_flow
        ) * selection.price
        selection["segment"] = seg
        rep.append(selection)
        for kind, frame in [("rejected", switches), ("replacement", selection)]:
            group = frame.assign(
                group=frame.reason if kind == "rejected" else frame.role_on
            )
            for label, rows in group.groupby("group"):
                vals = rows.groupby("i")[
                    ["gross0", "gross1", "excess0", "excess1"]
                ].mean()
                paths.append(
                    dict(
                        segment=seg,
                        sample=kind,
                        group=label,
                        opportunities=len(rows),
                        signals=rows.i.nunique(),
                        matched_names=rows.gross0.notna().sum(),
                        matched_dates=vals.gross0.notna().sum(),
                        **(vals.mean() * 10000).to_dict(),
                    )
                )
        # Direct date pairing for group-swaps; no one-to-one security pairing inferred.
        both = pd.concat(
            [
                switches.groupby("i")[["gross0", "gross1"]]
                .mean()
                .add_prefix("rejected_"),
                selection.groupby("i")[["gross0", "gross1"]].mean().add_prefix("new_"),
            ],
            axis=1,
        ).dropna()
        both["delta_first_bp"] = (both.new_gross0 - both.rejected_gross0) * 10000
        both["delta_second_bp"] = (both.new_gross1 - both.rejected_gross1) * 10000
        both.to_csv(RESULT / f"M1_paired_dates_seg{seg}.csv")
    panel = pd.concat(allp)
    panel.to_parquet(RESULT / "M1_daily_pnl.parquet", index=False)
    summary = panel.groupby(["arm", "segment", "role"])[
        ["gross", "fee", "net", "capital_days"]
    ].sum()
    summary["initial_CNY"] = CAP
    summary["net_fraction_of_initial"] = summary.net / CAP
    summary.reset_index().to_csv(RESULT / "M1_pnl.csv", index=False)
    s = pd.concat(sw)
    s.to_parquet(RESULT / "M1_gate_decisions.parquet", index=False)
    s["reduced"] = s.reduction > 0
    su = s.groupby(["segment", "reason"]).agg(
        rejected=("j", "size"),
        dates=("i", "nunique"),
        ridge=("ridge_readmitted", "sum"),
        ridge_goal_cny=("ridge_goal_cny", "sum"),
        net_reduced=("reduced", "sum"),
        shares_reduced=("reduction", "sum"),
        reduction_cny=("reduction_cny", "sum"),
        no_external=("no_external", "sum"),
        no_external_off_plan_cny=("no_external_plan_cny", "sum"),
    )
    idx = pd.MultiIndex.from_product(
        [[1, 2], ["high", "missing", "thin"]], names=su.index.names
    )
    su.reindex(idx, fill_value=0).to_csv(RESULT / "M1_gate_counts.csv")
    rp = pd.concat(rep)
    rp.to_parquet(RESULT / "M1_replacements.parquet", index=False)
    rp.groupby(["segment", "causes", "role_on"]).agg(
        count=("j", "size"), increment_cny=("increment_cny", "sum")
    ).to_csv(RESULT / "M1_replacement_counts.csv")
    roles = pd.concat(roles)
    roles.to_parquet(RESULT / "M1_seat_paths.parquet", index=False)
    for (arm, seg, role), g in roles.groupby(["arm", "segment", "role"]):
        dates = g.groupby("i")[["gross0", "gross1", "excess0", "excess1"]].mean()
        paths.append(
            dict(
                segment=seg,
                sample=arm,
                group=role,
                opportunities=len(g),
                signals=g.i.nunique(),
                matched_names=g.gross0.notna().sum(),
                matched_dates=dates.gross0.notna().sum(),
                **(dates.mean() * 10000).to_dict(),
            )
        )
    pd.DataFrame(paths).to_csv(RESULT / "M1_windows.csv", index=False)


if __name__ == "__main__":
    run()
