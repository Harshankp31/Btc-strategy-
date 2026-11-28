import io
import zipfile
from datetime import datetime, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="51 EMA BUY vs SELL", layout="wide")
st.title("51 EMA Strategy — BUY vs SELL Breakdown")

pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
years = st.selectbox("Years", [1, 2, 3, 5], index=3)
lookback = st.slider("Lookback Candles", 1, 4, 3)

sl_pts, tg_pts = (20.0, 40.0) if pair == "ETHUSDT" else (400.0, 800.0)
max_sl, max_tp, max_tr = (60.0, 80.0, 3) if pair == "ETHUSDT" else (1200.0, 1600.0, 3)


def months_list(n_yrs: int) -> list[str]:
    now = datetime.now(timezone.utc)
    y, m = now.year, now.month
    out = []
    for _ in range(n_yrs * 12):
        m -= 1
        if m == 0:
            m, y = 12, y - 1
        out.append(f"{y}-{m:02d}")
    return sorted(out)


@st.cache_data(show_spinner=False)
def load_klines(symbol: str, n_yrs: int) -> pd.DataFrame:
    frames = []
    for ym in months_list(n_yrs):
        url = f"https://data.binance.vision/data/spot/monthly/klines/{symbol}/15m/{symbol}-15m-{ym}.zip"
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                    with zf.open(zf.namelist()[0]) as f:
                        df_m = pd.read_csv(
                            f,
                            header=None,
                            usecols=[0, 1, 2, 3, 4],
                            names=["t", "o", "h", "l", "c"],
                        )
                        frames.append(df_m)
        except Exception:
            continue

    df = pd.concat(frames, ignore_index=True)
    df["ts"] = pd.to_numeric(df["t"]).apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
    df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
    for col in ["o", "h", "l", "c"]:
        df[col] = df[col].astype(float)
    df["dt"] = pd.to_datetime(df["ts"], unit="s")
    df["ema"] = df["c"].ewm(span=51, adjust=False).mean()
    return df


def detect_signal(i: int, up_f: bool, o: list, h: list, l: list, c: list, ema: list, lb: int, sl_v: float):
    for k in range(1, lb + 1):
        idx = i - k
        if idx < 52:
            break
        near = (abs(h[idx] - ema[idx]) <= sl_v) or (abs(l[idx] - ema[idx]) <= sl_v)
        if up_f and near and (c[idx] < o[idx]) and (h[i] > h[idx]):
            return "BUY", float(h[idx])
        if (not up_f) and near and (c[idx] > o[idx]) and (l[i] < l[idx]):
            return "SELL", float(l[idx])
    return None, None


if st.button("Run Backtest", type="primary"):
    with st.spinner("Downloading Binance archive data and running backtest..."):
        df = load_klines(pair, int(years))

        h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
        h1["up"] = (h1["c"] > h1["c"].ewm(span=51, adjust=False).mean()).shift(1)
        h1_map = {pd.Timestamp(idx): bool(val) for idx, val in h1["up"].dropna().items()}

        o = df["o"].tolist()
        h = df["h"].tolist()
        l = df["l"].tolist()
        c = df["c"].tolist()
        ema = df["ema"].tolist()
        days = df["dt"].dt.strftime("%Y-%m-%d").tolist()
        h1k = df["dt"].dt.floor("h").tolist()

        trades = []
        in_p = False
        side = ""
        sl = tg = 0.0
        e_day = ""
        cur_d = ""
        cnt = 0
        d_sl = d_tp = 0.0

        for i in range(55, len(df)):
            if days[i] != cur_d:
                cur_d, cnt, d_sl, d_tp = days[i], 0, 0.0, 0.0

            if in_p:
                hit_sl = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
                hit_tp = (h[i] >= tg) if side == "BUY" else (l[i] <= tg)
                if hit_sl:
                    trades.append({"Date": e_day, "Side": side, "Out": "SL", "Pts": -sl_pts})
                    if e_day == cur_d:
                        d_sl += sl_pts
                    in_p = False
                elif hit_tp:
                    trades.append({"Date": e_day, "Side": side, "Out": "TP", "Pts": tg_pts})
                    if e_day == cur_d:
                        d_tp += tg_pts
                    in_p = False
                continue

            if cnt >= max_tr or d_sl >= max_sl or d_tp >= max_tp:
                continue
            up_f = h1_map.get(h1k[i])
            if up_f is None:
                continue

            sig_side, sig_entry = detect_signal(i, up_f, o, h, l, c, ema, int(lookback), sl_pts)
            if sig_side == "BUY":
                in_p, side = True, "BUY"
                sl, tg = sig_entry - sl_pts, sig_entry + tg_pts
                e_day, cnt = days[i], cnt + 1
            elif sig_side == "SELL":
                in_p, side = True, "SELL"
                sl, tg = sig_entry + sl_pts, sig_entry - tg_pts
                e_day, cnt = days[i], cnt + 1

    res = pd.DataFrame(trades)
    if res.empty:
        st.warning("No trades found.")
    else:
        total_w = int((res["Out"] == "TP").sum())
        m1, m2, m3 = st.columns(3)
        m1.metric("Total Trades", len(res))
        m2.metric("Overall Win Rate %", round(total_w / len(res) * 100, 1))
        m3.metric("Total Net Points", round(float(res["Pts"].sum()), 1))

        st.subheader("BUY vs SELL Comparison")
        summary_rows = []
        for s_name in ["BUY", "SELL"]:
            sub = res[res["Side"] == s_name]
            w_cnt = int((sub["Out"] == "TP").sum())
            l_cnt = int((sub["Out"] == "SL").sum())
            wr = round(w_cnt / len(sub) * 100, 1) if len(sub) else 0.0
            pts = round(float(sub["Pts"].sum()), 1) if len(sub) else 0.0
            summary_rows.append({
                "Side": s_name,
                "Trades": len(sub),
                "TP": w_cnt,
                "SL": l_cnt,
                "Win Rate %": wr,
                "Net Points": pts,
            })
        st.dataframe(pd.DataFrame(summary_rows), hide_index=True, use_container_width=True)

        col_buy, col_sell = st.columns(2)
        with col_buy:
            st.subheader("Top 10 BUY Days")
            buy_daily = res[res["Side"] == "BUY"].groupby("Date", as_index=False)["Pts"].sum().sort_values("Pts", ascending=False)
            st.dataframe(buy_daily.head(10), hide_index=True, use_container_width=True)

        with col_sell: