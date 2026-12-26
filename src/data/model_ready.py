"""Kho đã xử lý → bộ dữ liệu sẵn sàng chạy mô hình (outputs/model_ready/).

model_ready_data.xlsx : data (coin × ngày, không ô trống), robustness_ucry, validation, event_sec, variables.
model_ready_data_event.zip : một dòng mỗi cặp tin GDELT–coin, cửa sổ theo docs/PREREG_EVENT.md.
Data_raw/ : giá, tiêu đề, hồ sơ SEC, UCRY, nhãn tay (không có thân bài).
Đơn vị: r, RV, CAR, AbsAR = %; RV = 100·√(tổng bình phương lợi suất giờ). Khác market_daily (rv chưa lấy căn).
NEG/POS = tỷ trọng tiêu đề có nhãn FinBERT xấu/tốt. Khác neg_sent/pos_sent (trung bình độ lớn cảm xúc).
Chạy: python -m src.data.model_ready
"""
from pathlib import Path
import shutil

import numpy as np
import pandas as pd

from src.data.market import daily_market
from src.evaluation.hourly_event import ASSETS, event_documents, event_observations, hourly_prices
from src.features.daily_index import NARR, topical
from src.features.validation import canonical_ids
from src.utils.common import CFG, D, O

OUTCOMES, LAGS, LEADS = ["r", "RV", "logVol"], range(1, 8), CFG["model"]["horizons"]
EVENT = {"0_0": "1h", "0_3": "4h", "0_23": "24h"}
VARIABLES = [
    ("symbol, date", "Asset and UTC day t", "Panel key"),
    ("split", "train to 30/06/2025; valid 01/07-31/12/2025; test from 01/01/2026, by day t",
     "Targets of the last 3 or 7 valid days fall in the test period: drop those rows when tuning"),
    ("r", "100 x ln(close_t / close_t-1)", "Binance USDT pair"),
    ("RV", "100 x sqrt(sum of squared hourly log returns in day t)", "Binance hourly bars"),
    ("logVol", "ln(1 + close x base volume of day t)", "Approximates daily USDT volume"),
    ("r_BTC", "r of BTC on day t", "Equals r for BTC: use only in ETH, SOL, BNB, XRP models"),
    ("*_lead1/3/7", "r, RV or logVol on day t+1, t+3, t+7 (single day, not cumulative)", "Dependent variables"),
    ("*_lag1..7", "r, RV or logVol on day t-1 ... t-7", "Controls"),
    ("SENT", "Mean of FinBERT P(positive) - P(negative) over day-t headlines", ""),
    ("SENT_LM, SENT_H4", "Mean of (pos - neg)/(pos + neg) words, Loughran-McDonald and Harvard IV-4", ""),
    ("NEG, POS", "Share of day-t headlines whose most likely FinBERT label is negative / positive", ""),
    ("NEWS", "ln(1 + number of headlines tagged to the asset on day t)", "0 when the asset has no own news"),
    ("NAR_k", "Share of day-t headlines assigned to narrative k",
     "The nine shares including NAR_other sum to 1: leave NAR_other out as the reference group"),
    ("n_own, n_all", "Headlines tagged to the asset / all crypto headlines on day t", ""),
    ("FALLBACK", "1 if the asset has no own headline on day t",
     "Tone and narrative variables then come from all crypto headlines"),
    ("UCRY_policy, UCRY_price", "Weekly cryptocurrency uncertainty index (Lucey et al., 2022)",
     "Sheet robustness_ucry; each week is used only after it ends; data end 2024 Q4"),
    ("LABEL", "Hand label of 300 headlines (positive, negative, neutral)", "Sheet validation"),
    ("news_id", "Row key of Data_raw/gdelt_headlines_*.zip (event file) or sec_filings.csv (sheet event_sec)", ""),
    ("T_d, t0", "Publication time of the item and open time of the first hourly bar after it (UTC)", ""),
    ("CAR_1h/4h/24h", "100 x sum of abnormal log returns over the first 1, 4 or 24 bars from t0",
     "ETH, SOL, BNB, XRP: market model with BTC over 144 hours ending 24 hours before t0. BTC: mean-adjusted"),
    ("AbsAR_*", "100 x sum of |return| minus its estimation-window mean, same windows", ""),
    ("AbVol_*", "Mean ln(1 + USDT volume) minus its estimation-window mean, same windows", ""),
    ("UNTAGGED", "1 if the item names none of the five assets", "Paired with BTC as general crypto news"),
]


def bars(asset, frame):
    files = list(D("raw", "x").parent.glob(f"{asset}_{frame}_*.parquet"))
    if len(files) != 1:
        raise ValueError(f"Expected one {frame} file for {asset}; found {len(files)}")
    end = pd.Timestamp(CFG["sample"]["end"], tz="UTC") + pd.Timedelta(days=1)
    return pd.read_parquet(files[0]).query("date < @end")


def market_panel(daily, hourly, asset):
    """Biến kết quả ngày t với độ trễ và mục tiêu theo ngày lịch; mục tiêu ngoài mẫu là NaN."""
    m = daily_market(daily, hourly, asset).set_index("date").asfreq("D")
    x = pd.DataFrame({"r": 100 * m.ret, "RV": 100 * np.sqrt(m.rv), "logVol": m.logvol})
    parts = [x] + [x.shift(k).add_suffix(f"_lag{k}") for k in LAGS] + [x.shift(-k).add_suffix(f"_lead{k}") for k in LEADS]
    return pd.concat(parts, axis=1).assign(symbol=asset)


def daily_text(news):
    """Chỉ số ngày từ tiêu đề đã chấm điểm (một dòng mỗi tin)."""
    top = news[["positive_prob", "negative_prob", "neutral_prob"]].idxmax(axis=1)
    x = pd.DataFrame({"n": 1, "SENT": news.finbert_sentiment, "SENT_LM": news.lm_net, "SENT_H4": news.hv_net,
                      "NEG": top.eq("negative_prob").astype(float), "POS": top.eq("positive_prob").astype(float),
                      **{f"NAR_{k}": news.narrative.eq(k).astype(float) for k in [*NARR, "other"]}})
    g = x.groupby(news.public_ts_utc.dt.floor("D"))
    return g.mean().assign(n=g.n.sum())


def text_panel(news, asset, everything=None):
    everything = daily_text(news) if everything is None else everything
    own = daily_text(news[news.asset_tags.map(lambda t: asset in list(t))]).reindex(everything.index)
    count, fallback = own.n.fillna(0), own.n.isna()
    out = own.where(~fallback, everything).drop(columns="n")
    return out.assign(NEWS=np.log1p(count), n_own=count.astype(int), n_all=everything.n.astype(int),
                      FALLBACK=fallback.astype(int), symbol=asset)


def panel(markets, news):
    """Ghép và chỉ giữ ngày đủ dữ liệu; trả (panel sạch, các ngày bị bỏ)."""
    days = pd.date_range(CFG["sample"]["start"], CFG["sample"]["end"], tz="UTC")
    everything = daily_text(news)
    full = pd.concat([m.join(text_panel(news, a, everything).drop(columns="symbol")).reindex(days).assign(symbol=a)
                      for a, m in markets.items()]).rename_axis("date").reset_index()
    full["r_BTC"] = full.date.map(full[full.symbol.eq("BTC")].set_index("date").r)
    bad = full.loc[full.isna().any(axis=1), "date"].unique()                 # bỏ cả ngày để panel cân bằng
    full = full[~full.date.isin(bad)]
    cut = [pd.Timestamp(CFG["split"][k], tz="UTC") for k in ("train_end", "valid_end")]
    full["split"] = np.select([full.date <= cut[0], full.date <= cut[1]], ["train", "valid"], "test")
    head = ["symbol", "date", "split", *[f"{v}_lead{k}" for v in OUTCOMES for k in LEADS], *OUTCOMES, "r_BTC"]
    lags = [f"{v}_lag{k}" for v in OUTCOMES for k in LAGS]
    full["date"] = full.date.dt.tz_localize(None)
    return full[[*head, *[c for c in full if c not in {*head, *lags}], *lags]].reset_index(drop=True), pd.DatetimeIndex(bad)


def event_table(events, news_id):
    names = {f"{a}_{w}": f"{b}_{h}" for w, h in EVENT.items() for a, b in (("car", "CAR"), ("absret", "AbsAR"), ("volume", "AbVol"))}
    e = events.dropna(subset=list(names)).copy()
    e[[c for c in names if not c.startswith("volume")]] *= 100
    e = e.assign(news_id=e.doc_id.map(news_id).astype(int), T_d=e.public_ts_utc.dt.strftime("%Y-%m-%d %H:%M"),
                 t0=e.t0.dt.strftime("%Y-%m-%d %H:%M"), UNTAGGED=e.missing_coin_text.astype(int))
    e = e.rename(columns={**names, "asset": "symbol", "finbert_sentiment": "SENT", "lm_net": "SENT_LM", "narrative": "NARRATIVE"})
    return e[["news_id", "symbol", "source", "T_d", "t0", "NARRATIVE", "SENT", "SENT_LM", "UNTAGGED", *names.values()]].round(3)


def validation_table(labels, docs, scores):
    v = labels.assign(score_id=canonical_ids(labels.doc_id, docs)).merge(
        scores.rename(columns={"doc_id": "score_id"}), on="score_id", how="left", validate="many_to_one")
    v = v.rename(columns={"label_sentiment": "LABEL", "label_narrative": "LABEL_narrative", "finbert_sentiment": "SENT",
                          "lm_net": "SENT_LM", "hv_net": "SENT_H4", "narrative": "NAR_predicted"})
    return v[["doc_id", "public_ts_utc", "title", "LABEL", "LABEL_narrative", "SENT", "positive_prob", "negative_prob",
              "neutral_prob", "SENT_LM", "SENT_H4", "NAR_predicted"]]


def write_xlsx(path, sheets):
    with pd.ExcelWriter(path, engine="xlsxwriter", datetime_format="yyyy-mm-dd",
                        engine_kwargs={"options": {"strings_to_formulas": False, "strings_to_urls": False}}) as w:
        for name, d in sheets.items():
            d.to_excel(w, sheet_name=name, index=False, freeze_panes=(1, 0))
            for i, c in enumerate(d.columns):
                w.sheets[name].set_column(i, i, {"title": 70, "definition": 80, "note": 95}.get(c, max(11, min(len(str(c)) + 2, 28))))


def write_raw(out, news, sec, labels):
    out.mkdir(parents=True, exist_ok=True)
    for frame, name in (("1d", "binance_daily_ohlcv"), ("1h", "binance_hourly_ohlcv")):
        b = pd.concat([bars(a, frame).assign(symbol=f"{a}USDT") for a in ASSETS])
        b = b[["symbol", "date", "open", "high", "low", "close", "volume"]].assign(date=b.date.dt.strftime("%Y-%m-%d %H:%M"))
        b.to_csv(out / f"{name}.zip", index=False, compression={"method": "zip", "archive_name": f"{name}.csv"})
    cols = ["news_id", "doc_id", "title", "url", "first_seen_utc", "published_at_utc", "public_ts_utc", "asset_tags"]
    scored = ["narrative", "positive_prob", "negative_prob", "neutral_prob", "lm_net", "hv_net"]
    half = news.public_ts_utc.dt.year.astype(str) + "H" + ((news.public_ts_utc.dt.month > 6) + 1).astype(str)
    for k, d in news.assign(asset_tags=news.asset_tags.map("|".join)).groupby(half):
        d = d[cols + scored].assign(**d[scored[1:]].round(5))
        d.to_csv(out / f"gdelt_headlines_{k}.zip", index=False, encoding="utf-8-sig",
                 compression={"method": "zip", "archive_name": f"gdelt_headlines_{k}.csv", "compresslevel": 9})
    sec.assign(asset_tags=sec.asset_tags.map("|".join))[["news_id", "doc_id", "title", "url", "public_ts_utc", "asset_tags"]
                                                       ].to_csv(out / "sec_filings.csv", index=False)
    labels.to_csv(out / "hand_labels_300.csv", index=False, encoding="utf-8-sig")
    shutil.copyfile(D("raw", "ucry", "ucry_weekly.csv"), out / "ucry_weekly.csv")


def main():
    out = O("model_ready", "x").parent
    docs = topical(pd.read_parquet(D("interim", "documents.parquet")))
    scores = pd.read_parquet(D("interim", "doc_scores.parquet"))
    en = docs[docs.is_canonical & docs.lang.eq("en")].sort_values(["public_ts_utc", "doc_id"])
    news = en[en.source.eq("gdelt")].merge(scores, on="doc_id", validate="one_to_one")
    sec = en[en.source.eq("sec")].reset_index(drop=True)
    for d in (news, sec):
        d["news_id"] = range(1, len(d) + 1)
    data, dropped = panel({a: market_panel(bars(a, "1d"), bars(a, "1h"), a) for a in ASSETS}, news)
    ucry = pd.read_parquet(D("processed", "ucry_daily.parquet")).dropna()
    ucry = ucry.assign(date=pd.to_datetime(ucry.date, utc=True).dt.tz_localize(None))[["date", "ucry_policy", "ucry_price"]]
    ucry.columns = ["date", "UCRY_policy", "UCRY_price"]
    event_docs, _ = event_documents(docs, scores, CFG["split"]["train_end"])
    end = pd.Timestamp(CFG["sample"]["end"], tz="UTC") + pd.Timedelta(days=1)
    prices = {a: p[p.index < end] for a, p in hourly_prices().items()}
    events = event_table(event_observations(event_docs, prices),
                         {**dict(zip(news.doc_id, news.news_id)), **dict(zip(sec.doc_id, sec.news_id))})
    labels = pd.read_csv(D("interim", "validation_sample.csv"))
    variables = pd.DataFrame([*VARIABLES, ("REMOVED DAYS", f"{len(dropped)} days are removed for all assets",
                                           ", ".join(dropped.sort_values().strftime("%Y-%m-%d")))],
                             columns=["variable", "definition", "note"])
    write_xlsx(out / "model_ready_data.xlsx", {
        "data": data, "robustness_ucry": data.merge(ucry, on="date"), "validation": validation_table(labels, docs, scores),
        "event_sec": events[events.source.eq("sec")].drop(columns=["source", "SENT"]), "variables": variables})
    events[events.source.eq("gdelt")].drop(columns="source").to_csv(
        out / "model_ready_data_event.zip", index=False,
        compression={"method": "zip", "archive_name": "model_ready_data_event.csv", "compresslevel": 9})
    write_raw(out / "Data_raw", news, sec, labels)
    print(f"{len(data)} dòng panel, bỏ {len(dropped)} ngày; {len(news)} tiêu đề, {len(sec)} hồ sơ SEC, {len(events)} cặp sự kiện")


if __name__ == "__main__":
    main()
