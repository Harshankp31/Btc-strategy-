import io, zipfile
from datetime import datetime, timezone
import pandas as pd, requests, streamlit as st

st.set_page_config(page_title="51 EMA Backtest", layout="wide")
st.title("51 EMA Strategy Backtest")

pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
years = st.selectbox("Years", [1, 2, 3, 5], index=3)
lookback = st.slider("Lookback", 1, 4, 3)

sl_pts, tg_pts = (20.0, 40.0) if pair == "ETHUSDT" else (400.0, 800.0)
max_sl, max_tp, max_tr = (60.0, 80.0, 3) if pair == "ETHUSDT" else (1200.0, 1600.0, 3)


def months_list(n_yrs):
    now = datetime.now(timezone.utc)
    y, m, out = now.year, now.month, []
    for _ in range(n_yrs * 12):
        m -= 1
        if m == 0:
            m, y = 12, y - 1
        out.append(f"{y}-{m:02d}")
    return sorted(out)


@st.cache_data(show_spinner=False)
def load_klines(sym, n_yrs):
    rows = []
    for ym in months_list(n_yrs):
        url = f"https://data.binance.vision/data/spot/monthly/klines/{sym}/15m/{sym}-15m-{ym}.zip"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                    with zf.open(zf.namelist()[0]) as f:
                        rows.append(pd.read_csv(f, header=None, usecols=[0, 1, 2, 3, 4], names=["t", "o", "h", "l", "c"]))
        except Exception:
            pass
    df = pd.concat(rows, ignore_index=True)
    df["ts"] = pd.to_numeric(df["t"]).apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    for k in ["o", "h", "l", "c"]:
        df[k] = df[k].astype(float)
    df["dt"] = pd.to_datetime(df["ts"], unit="s")
    df["ema"] = df["c"].ewm(span=51, adjust=False).mean()
    return df


if st.button("Run Backtest", type="primary"):
    df = load_klines(pair, int(years))
    h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
    h1["up"] = (h1["c"] > h1["c"].ewm(span=51, adjust=False).mean()).shift(1)
    h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}

    o, h, l, c, ema = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema"].tolist()
    days = df["dt"].dt.strftime("%Y-%m-%d").tolist()
    h1k = df["dt"].dt.floor("h").tolist()

    trades, in_p, side, sl, tg, e_day = [], False, "", 0.0, 0.0, ""
    cur_d, cnt, d_sl, d_tp = "", 0, 0.0, 0.0

    for i in range(55, len(df)):
        if days[i] != cur_d:
            cur_d, cnt, d_sl, d_tp = days[i], 0, 0.0, 0.0
        if in_p:
            hit_sl = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
            hit_tp = (h[i] >= tg) if side == "BUY" else (l[i] <= tg)
            if hit_sl:
                trades.append({"Date": e_day, "Out": "SL", "Pts": -sl_pts})
                if e_day == cur_d:
                    d_sl += sl_pts
                in_p = False
            elif hit_tp:
                trades.append({"Date": e_day, "Out": "TP", "Pts": tg_pts})
                if e_day == cur_d:
                    d_tp += tg_pts
                in_p = False
            continue

        if cnt >= max_tr or d_sl >= max_sl or d_tp >= max_tp:
            continue
        up_f = h1_map.get(h1k[i])
        if up_f is None:
            continue

        for k in range(1, int(lookback) + 1):
            idx = i - k
            if idx < 52:
                break
            near = abs(h[idx] - ema[idx]) <= sl_pts or abs(l[idx] - ema[idx]) <= sl_pts
            if up_f and near and c[idx] < o[idx] and h[i] > h[idx]:
                in_p, side, sl, tg, e_day, cnt = True, "BUY", h[idx] - sl_pts, h[idx] + tg_pts, days[i], cnt + 1
                break
            if (not up_f) and near and c[idx] > o[idx] and l[i] < l[idx]:
                in_p, side, sl, tg, e_day, cnt = True, "SELL", l[idx] + sl_pts, l[idx] - tg_pts, days[i], cnt + 1
                break

    res = pd.DataFrame(trades)
    w = int((res["Out"] == "TP").sum())
    c1, c2, c3 = st.columns(3)
    c1.metric("Trades", len(res))
    c2.metric("Win Rate %", round(w / len(res) * 100, 1))
    c3.metric("Net Points", round(res["Pts"].sum(), 1))

    res["tp"] = (res["Out"] == "TP").astype(int)
    res["sl"] = (res["Out"] == "SL").astype(int)
    daily = res.groupby("Date", as_index=False).agg({"Pts": ["count", "sum"], "tp": "sum", "sl": "sum"})
    daily.columns = ["Date", "Trades", "Net_Pts", "TP", "SL"]

    st.subheader("Top 10 Best Days")
    st.dataframe(daily.sort_values("Net_Pts", ascending=False).head(10), hide_index=True)

    st.subheader("Top 10 Worst SL Days")
    st.dataframe(daily.sort_values("SL", ascending=False).head(10), hide_index=True)