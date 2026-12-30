"""Phương trình (1)–(3) của manuscript, ước lượng trên outputs/model_ready/model_ready_data.xlsx.

(1) y_{t+h} ~ SENT + 8 NAR_k + NEWS + y_{t..t-7} + r_BTC (r_BTC chỉ cho altcoin; NAR_other là nhóm tham chiếu)
(2) RV_{t+1} ~ NEG + POS + RV_{t..t-7} + r_BTC; Wald H0: b_NEG = b_POS; kèm hồi quy phân vị
(3) VAR(SENT, r, RV, logVol), lag theo AIC; chuỗi ADF p >= 0.05 được lấy sai phân bậc 1; Granger hai chiều
spec = 'manuscript' như trên; 'drop_y_t' là bản viết trước 30/12/2026 (y từ t-1), giữ làm kiểm tra độ nhạy.
OLS HAC, lag = max(hac_lags, h-1). Chỉ dùng ngày có target <= split.valid_end; tập test không được đọc vào.
Họ Holm: (spec, thước đo cảm xúc, horizon) cho từng nhóm hệ số; 5 coin cho Wald; toàn bộ 30 kiểm định cho Granger.
Chạy: python -m src.models.manuscript
"""
import argparse
from pathlib import Path

import numpy as np
import pandas as pd
import statsmodels.api as sm
from statsmodels.stats.multitest import multipletests
from statsmodels.tsa.api import VAR
from statsmodels.tsa.stattools import adfuller

from src.features.daily_index import NARR
from src.models.econometrics import regress
from src.utils.common import CFG, O

OUTCOMES, TONES, SPECS = ["r", "RV", "logVol"], ["SENT", "SENT_LM", "SENT_H4"], ["manuscript", "drop_y_t"]
NAR = [f"NAR_{k}" for k in NARR]
SYSTEM = ["SENT", *OUTCOMES]


def development(data, horizon):
    """Ngày t có target t+h không vượt valid_end."""
    cutoff = pd.Timestamp(CFG["split"]["valid_end"]) - pd.Timedelta(days=horizon)
    return data[data.date <= cutoff]


def controls(y, symbol, spec):
    current = [] if spec == "drop_y_t" else [y]
    # Với BTC, r_BTC chính là r nên không đưa vào.
    return [*current, *[f"{y}_lag{i}" for i in range(1, 8)], *(["r_BTC"] if symbol != "BTC" else [])]


def holm(table, family):
    out = table.copy()
    out["p_holm"] = out.groupby(family).pvalue.transform(lambda p: multipletests(p, method="holm")[1]) if family \
        else multipletests(out.pvalue, method="holm")[1]
    return out


def equation1(data):
    rows = []
    for h in CFG["model"]["horizons"]:
        for symbol, d in development(data, h).groupby("symbol"):
            for spec in SPECS:
                for tone in TONES:
                    for y in OUTCOMES:
                        fit = regress(d, f"{y}_lead{h}", [tone, *NAR, "NEWS", *controls(y, symbol, spec)],
                                      max(CFG["model"]["hac_lags"], h - 1))
                        ci = fit.conf_int()
                        rows += [dict(spec=spec, tone=tone, horizon=h, symbol=symbol, outcome=y, term=t, coef=fit.params[t],
                                      se=fit.bse[t], ci_low=ci.loc[t, 0], ci_high=ci.loc[t, 1], pvalue=fit.pvalues[t],
                                      sd_term=d[t].std(), nobs=int(fit.nobs), r2=fit.rsquared) for t in [tone, *NAR, "NEWS"]]
    table = pd.DataFrame(rows)
    table["group"] = np.where(table.term.str.startswith("NAR_"), "NAR", np.where(table.term == "NEWS", "NEWS", "tone"))
    return holm(table, ["spec", "tone", "horizon", "group"])


def equation2(data):
    wald, quantiles = [], []
    for symbol, d in development(data, 1).groupby("symbol"):
        for spec in SPECS:
            x = ["NEG", "POS", *controls("RV", symbol, spec)]
            fit = regress(d, "RV_lead1", x, CFG["model"]["hac_lags"])
            test = fit.t_test("NEG = POS")
            wald.append(dict(spec=spec, symbol=symbol, beta_neg=fit.params.NEG, p_neg=fit.pvalues.NEG, beta_pos=fit.params.POS,
                             p_pos=fit.pvalues.POS, neg_minus_pos=float(test.effect[0]), se=float(test.sd.squeeze()),
                             pvalue=float(test.pvalue), nobs=int(fit.nobs)))
            for tau in (.1, .5, .9):
                q = sm.QuantReg(d.RV_lead1, sm.add_constant(d[x])).fit(q=tau, max_iter=5000)
                t = q.t_test("NEG = POS")
                quantiles.append(dict(spec=spec, symbol=symbol, tau=tau, beta_neg=q.params.NEG, beta_pos=q.params.POS,
                                      neg_minus_pos=float(t.effect[0]), pvalue=float(t.pvalue), nobs=int(q.nobs)))
    return holm(pd.DataFrame(wald), ["spec"]), holm(pd.DataFrame(quantiles), ["spec"])


def longest_run(d):
    d = d.sort_values("date").set_index("date")
    runs = d.index.to_series().diff().ne(pd.Timedelta(days=1)).cumsum()
    return max((part for _, part in d.groupby(runs)), key=len).asfreq("D")


def equation3(data):
    rows = []
    for symbol, d in data[data.date <= pd.Timestamp(CFG["split"]["valid_end"])].groupby("symbol"):
        z = longest_run(d)[SYSTEM]
        adf = {c: adfuller(z[c], autolag="AIC")[1] for c in SYSTEM}
        differenced = [c for c in SYSTEM if adf[c] >= .05]
        z = z.assign(**{c: z[c].diff() for c in differenced}).dropna()
        model = VAR(z)
        lag = max(1, model.select_order(CFG["model"]["var_maxlags"]).selected_orders["aic"])
        fit = model.fit(lag)
        for y in OUTCOMES:
            for caused, causing in [(y, "SENT"), ("SENT", y)]:
                t = fit.test_causality(caused, [causing], kind="f")
                rows.append(dict(symbol=symbol, causing=causing, caused=caused, lag=lag, statistic=t.test_statistic, pvalue=t.pvalue,
                                 differenced=",".join(differenced) or "none", stable=bool(fit.is_stable()), nobs=len(z),
                                 start=z.index.min(), end=z.index.max()))
    return holm(pd.DataFrame(rows), None)


def run(data):
    wald, quantiles = equation2(data)
    return {"eq1": equation1(data), "eq2_wald": wald, "eq2_quantiles": quantiles, "eq3_granger": equation3(data)}


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--data", default=str(O("model_ready", "model_ready_data.xlsx")))
    parser.add_argument("--output", default=str(O("tables", "manuscript", "x").parent))
    args = parser.parse_args()
    output = Path(args.output)
    output.mkdir(parents=True, exist_ok=True)
    for name, table in run(pd.read_excel(args.data, sheet_name="data")).items():
        table.to_csv(output / f"{name}.csv", index=False)
        print(name, len(table), "p<.05:", int(table.pvalue.lt(.05).sum()), "Holm:", int(table.p_holm.lt(.05).sum()))


if __name__ == "__main__":
    main()
