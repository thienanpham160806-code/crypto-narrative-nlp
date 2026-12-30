import numpy as np
import pandas as pd
import pytest

from src.models import manuscript as ms

SYMBOLS = ["BTC", "ETH"]


@pytest.fixture(scope="module")
def data():
    rng, frames = np.random.default_rng(42), []
    dates = pd.date_range("2024-01-01", "2026-03-31")
    btc = rng.normal(size=len(dates))
    for s in SYMBOLS:
        d = pd.DataFrame(dict(date=dates, symbol=s, r_BTC=btc, NEWS=rng.normal(size=len(dates))))
        d[["SENT", "SENT_LM", "SENT_H4", "NEG", "POS"]] = rng.normal(size=(len(d), 5))
        d[ms.NAR + ["NAR_other"]] = rng.dirichlet(np.ones(9), len(d))
        for y in ms.OUTCOMES:
            d[y] = 2 * d.SENT.shift(1) + d.NEG.shift(1) * 3 + rng.normal(size=len(d)) * .1
            for k in range(1, 8):
                d[f"{y}_lag{k}"] = d[y].shift(k)
            for h in (1, 3, 7):
                d[f"{y}_lead{h}"] = d[y].shift(-h)
        frames.append(d.dropna())
    return pd.concat(frames, ignore_index=True)


def test_controls_match_equation_1():
    assert ms.controls("RV", "ETH", "manuscript") == ["RV"] + [f"RV_lag{i}" for i in range(1, 8)] + ["r_BTC"]
    assert "r_BTC" not in ms.controls("r", "BTC", "manuscript")
    assert ms.controls("r", "ETH", "drop_y_t")[0] == "r_lag1"
    assert len(ms.NAR) == 8 and "NAR_other" not in ms.NAR


def test_targets_never_reach_the_test_period(data):
    for h in (1, 3, 7):
        assert (ms.development(data, h).date + pd.Timedelta(days=h)).max() == pd.Timestamp("2025-12-31")


def test_test_period_values_do_not_change_estimates(data):
    changed = data.copy()
    late = changed.date > pd.Timestamp("2025-12-31")
    changed.loc[late, changed.columns.drop(["date", "symbol"])] = 99.
    for name, table in ms.run(data).items():
        pd.testing.assert_frame_equal(table, ms.run(changed)[name])


def test_known_effects_are_recovered(data):
    tables = ms.run(data)
    e = tables["eq1"]
    e = e[(e.term == "SENT") & (e.horizon == 1)]
    assert e.coef.between(1.4, 2.6).all() and (e.p_holm < .05).all()
    w = tables["eq2_wald"]
    assert w.neg_minus_pos.between(2.4, 3.6).all()
    g = tables["eq3_granger"]
    assert (g[g.causing == "SENT"].p_holm < .05).all() and len(g) == 6 * len(SYMBOLS)


def test_longest_run_does_not_bridge_gaps(data):
    d = data[data.symbol == "BTC"]
    gap = d[~d.date.between("2024-03-01", "2024-03-05")]
    assert ms.longest_run(gap).index.min() == pd.Timestamp("2024-03-06")
