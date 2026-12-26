import numpy as np
import pandas as pd
import pytest

from src.data import model_ready as mr
from src.data.build_documents import tag
from src.data.news_gdelt import on_topic
from src.features.daily_index import topical

OFF = ["Assistant Professor job with ETH Zurich", "Procurement Notices - UNDP-ETH-00436 - Consultant", "Dimethyl Ether Market Report",
       "King Charles at the 'end of his tether'", "Cryptosporidium outbreak confirmed", "Post-quantum cryptography market",
       "Hidden risks of your Air BnB's WiFi", "BNB: Bulgaria Must Join the Eurozone", "Man arrested after he cut tether"]
ON = ["ETH Price Tops $3,000", "Ether ETFs face Senate opposition", "Tether invests in Juventus", "BNB Chain Q2 report",
      "Rocket Pool ETH Trading Up 3%", "IBM and ETH Zurich study Bitcoin mining", "Cryptocurrencies rally"]


@pytest.mark.parametrize("title", OFF)
def test_ambiguous_keywords_are_off_topic(title):
    assert not on_topic(title)


@pytest.mark.parametrize("title", ON)
def test_crypto_titles_stay(title):
    assert on_topic(title)


def test_tags_ignore_ambiguous_phrases():
    assert tag("IBM and ETH Zurich study Bitcoin mining") == ["BTC"]


def test_topical_only_filters_gdelt_english():
    docs = pd.DataFrame(dict(source=["gdelt", "sec", "gdelt"], lang="en", title=[OFF[0], OFF[0], ON[0]], asset_tags=[["ETH"]] * 3))
    out = topical(docs)
    assert list(out.index) == [1, 2] and out.asset_tags[2] == ["ETH"]


def candles(days=400):
    h = pd.date_range("2022-12-23", periods=days * 24, freq="h", tz="UTC")
    close = np.exp(np.random.default_rng(0).normal(0, .01, len(h)).cumsum())
    hourly = pd.DataFrame(dict(date=h, close=close, volume=1e6))
    return hourly.iloc[23::24].assign(date=lambda x: x.date.dt.floor("D")), hourly


def headlines(dates, tags):
    n = len(dates)
    return pd.DataFrame(dict(public_ts_utc=dates, asset_tags=tags, finbert_sentiment=np.linspace(-1, 1, n), lm_net=0., hv_net=0.,
                             positive_prob=.2, negative_prob=.7, neutral_prob=.1, narrative="defi"))


def test_leads_and_lags_follow_the_calendar_and_rv_is_scaled():
    daily, hourly = candles()
    m = mr.market_panel(daily, hourly, "BTC")
    t = pd.Timestamp("2023-06-01", tz="UTC")
    day = pd.Timedelta(days=1)
    assert m.r_lead1[t] == m.r[t + day] and m.RV_lag7[t] == m.RV[t - 7 * day]
    r = np.log(hourly.set_index("date").close).diff()
    assert m.RV[t] == pytest.approx(100 * np.sqrt((r[t:t + day - pd.Timedelta(hours=1)] ** 2).sum()))
    assert m.r_lead7.tail(7).isna().all()


def test_panel_is_complete_balanced_and_flags_fallback(monkeypatch):
    monkeypatch.setitem(mr.CFG, "sample", {**mr.CFG["sample"], "start": "2023-01-01", "end": "2023-12-31"})
    daily, hourly = candles()
    days = pd.date_range("2023-01-01", "2023-12-31", tz="UTC").delete(100)          # một ngày không có tin
    news = headlines(days, [["BTC"] if i % 2 else [] for i in range(len(days))])
    out, bad = mr.panel({a: mr.market_panel(daily, hourly, a) for a in ("BTC", "ETH")}, news)
    assert not out.isna().any().any() and out.groupby("date").size().eq(2).all()
    assert pd.Timestamp("2023-04-11", tz="UTC") in bad
    eth = out[out.symbol.eq("ETH")]
    assert eth.FALLBACK.all() and eth.NEWS.eq(0).all() and eth.SENT.notna().all()
    assert np.allclose(out.filter(like="NAR_").sum(axis=1), 1) and out.NEG.eq(1).all()
