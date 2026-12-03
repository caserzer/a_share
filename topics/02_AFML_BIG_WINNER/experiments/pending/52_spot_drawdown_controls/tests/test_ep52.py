"""Regression cases for time ordering, open-ended memberships and capital conservation."""
from pathlib import Path
import sys

import numpy as np
import pandas as pd
import pytest

sys.path.insert(0,str(Path(__file__).resolve().parents[1]/"code"))
import controls52
import funds52
import signals52
from measure52 import episodes


@pytest.mark.parametrize("budget,h5",[(0,0),(.6,0),(.8,1),(.75,.46),(1,.9)])
def test_seat_budgets_sum_to_total(budget,h5):
    rates=controls52.leg_rates(budget,h5)
    assert np.all((0<=rates)&(rates<=1))
    assert np.dot(rates,[.7,.3])==pytest.approx(budget)


def test_distributed_seats_keep_intervals_and_empty():
    assert controls52.dispersed(list(range(6)),3)==[1,3,5]
    assert controls52.dispersed(list(range(6)),0)==[]


def test_sector_open_end_and_ambiguous_overlap(monkeypatch):
    source=pd.DataFrame(dict(ts_code=["600000.SH"]*2,l2_code=["A","B"],
                    in_date=["20210101","20210104"],out_date=[None,"20210107"]))
    monkeypatch.setattr(pd,"read_parquet",lambda _:source.copy())
    result=signals52.sector_panel(pd.date_range("2021-01-01",periods=8),pd.Index(["SH600000"]))
    assert result[:,0].tolist()==[0,1,1,0,0,0,0,1]


def test_unmatured_returns_are_invisible():
    days=pd.date_range("2021-01-01",periods=185)
    frame=pd.DataFrame(dict(entry_idx=np.arange(130),instrument="a",r=1,q=1,N=2))
    prices=np.full((185,1),10.)
    after=prices.copy()
    after[80:]=40.
    a=signals52.opportunity(prices,frame,pd.Index(["a"]),days)
    b=signals52.opportunity(after,frame,pd.Index(["a"]),days)
    for h in (5,10):
        np.testing.assert_allclose(a[h][:81],b[h][:81],equal_nan=True)
        assert b[h][81,4]>a[h][81,4]


def test_distinct_underwater_intervals_and_unrecovered():
    nav=pd.Series([5,4,5.5,5,6,4.2],index=pd.date_range("2021-01-01",periods=6))
    out=episodes(nav)
    assert [r["depth"] for r in out]==pytest.approx([.30,.20,1-5/5.5])
    assert out[0]["recovery"] is None and out[1]["recovery"]==nav.index[2]


def test_etf_fee_and_price_precision():
    assert funds52.fee(0)==0
    assert funds52.fee(1200000)==500
    assert funds52.fee(5000000)==1500
    assert funds52.cents(123.455)==12346
