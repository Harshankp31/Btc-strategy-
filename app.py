import io
import zipfile
from datetime import datetime, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="51 EMA 5Y Backtest", layout="wide")
st.title("51 EMA Strategy — 5-Year Backtest & Daily Breakdown")

pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
years = st.selectbox("Years", [1, 2, 3, 5], index=3)
trend_source = st.selectbox("Trend Filter", ["15M 51 EMA", "1H 51 EMA"])
lookback = st.slider("Setup Lookback (candles)", 1, 4, 3)

if pair == "ETHUSDT":
    sl_pts, tg_pts = 20.0, 40.0
    def_sl, def_tp = 60.0, 80.0
else:
    sl_pts, tg_pts = 400.0, 800.0
    def_sl, def_tp = 1200.0, 1600.0

max_daily_sl = st.number_input("Max SL Points / Day", min_value=0.0, value=def_sl, step=sl_pts)
max_daily_tp = st.number_input("Max TP Points / Day", min_value=0.0, value=def_tp, step=tg_pts)
max_trades_day = st.number_input("Max Trades / Day", min_value=1, max_value=30, value=3, step=1)


def get_months(n_years):
    now = datetime.now(timezone.utc)
    y, m = now.year, now.month
    out = []
    for _ in range(n_years * 12):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        out.append(f"{y}-{m:02d}")
    return sorted(out)


@st.cache_data(ttl=3600, show_spinner=False)
def load_15m_data(symbol, n_years):
    frames = []
    base = f"https://data.binance.vision/data/spot/monthly/klines/{symbol}/15m"
    for ym in get_months(n_years):
        url = f"{base}/{symbol}-15m-{ym}.zip"
        try:
            r = requests.get(url, timeout=15)
            if r.status_code == 200:
                with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
                    with zf.open(zf.namelist()[0]) as f:
                        df_m = pd.read_csv(
                            f,
                            header=None,
                            usecols=[0, 1, 2, 3, 4, 5],
                            names=["open_time", "open", "high", "low", "close", "volume"],
                        )
                        frames.append(df_m)
        except Exception:
            pass
    if not frames:
        raise RuntimeError("No historical data downloaded")
    df = pd.concat(frames, ignore_index=True)
    df["open_time"] = pd.to_numeric(df["open_time"])
    df["ts"] = df["open_time"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
    df = df.drop_duplicates(subset=["ts"]).sort_values("ts").reset_index(drop=True)
    for c in ["open", "high", "low", "close", "volume"]:
        df[c] = df[c].astype(float)
    df["dt"] = pd.to_datetime(df["ts"], unit="s")
    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df


if st.button("Run Backtest", type="primary"):
    with st.spinner("Running backtest..."):
        try:
            df_15m = load_15m_data(pair, int(years))
            df_1h = (
                df_15m.set_index("dt")
                .resample("1h")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
                .dropna()
            )
            df_1h["ema51"] = df_1h["close"].ewm(span=51, adjust=False).mean()
            df_1h["prev_up"] = (df_1h["close"] > df_1h["ema51"]).shift(1)
            h1_map = {pd.Timestamp(idx): bool(val) for idx, val in df_1h["prev_up"].dropna().items()}

            o = df_15m["open"].to_numpy(dtype=float)
            h = df_15m["high"].to_numpy(dtype=float)
            l = df_15m["low"].to_numpy(dtype=float)
            c = df_15m["close"].to_numpy(dtype=float)
            ema = df_15m["ema51"].to_numpy(dtype=float)
            dt_series = pd.to_datetime(df_15m["dt"])
            days = dt_series.dt.strftime("%Y-%m-%d").tolist()
            h1_keys = dt_series.dt.floor("h").tolist()
            time_strs = dt_series.dt.strftime("%Y-%m-%d %H:%M").tolist()

            trades = []
            in_pos = False
            side = ""
            entry = 0.0
            sl = 0.0
            tg = 0.0
            e_time = ""
            e_day = ""

            cur_day = ""
            d_trades = 0
            d_sl = 0.0
            d_tp = 0.0

            for i in range(55, len(df_15m)):
                day = days[i]
                if day != cur_day:
                    cur_day = day
                    d_trades = 0
                    d_sl = 0.0
                    d_tp = 0.0

                if in_pos and side == "BUY":
                    if l[i] <= sl:
                        trades.append({"Date": e_day, "Entry Time": e_time, "Side": "BUY", "Outcome": "SL HIT", "Points": -sl_pts})
                        if e_day == cur_day:
                            d_sl += sl_pts
                        in_pos = False
                    elif h[i] >= tg:
                        trades.append({"Date": e_day, "Entry Time": e_time, "Side": "BUY", "Outcome": "TARGET HIT", "Points": tg_pts})
                        if e_day == cur_day:
                            d_tp += tg_pts
                        in_pos = False
                    continue

                if in_pos and side == "SELL":
                    if h[i] >= sl:
                        trades.append({"Date": e_day, "Entry Time": e_time, "Side": "SELL", "Outcome": "SL HIT", "Points": -sl_pts})
                        if e_day == cur_day:
                            d_sl += sl_pts
                        in_pos = False
                    elif l[i] <= tg:
                        trades.append({"Date": e_day, "Entry Time": e_time, "Side": "SELL", "Outcome": "TARGET HIT", "Points": tg_pts})
                        if e_day == cur_day:
                            d_tp += tg_pts
                        in_pos = False
                    continue

                if d_trades >= max_trades_day:
                    continue
                if max_daily_sl > 0 and d_sl >= max_daily_sl:
                    continue
                if max_daily_tp > 0 and d_tp >= max_daily_tp:
                    continue

                if trend_source == "1H 51 EMA":
                    up_flag = h1_map.get(h1_keys[i])
                    if up_flag is None:
                        continue
                    is_up = bool(up_flag)
                    is_dn = not is_up
                else:
                    is_up = bool(c[i - 1] > ema[i - 1])
                    is_dn = bool(c[i - 1] < ema[i - 1])

                for k in range(1, int(lookback) + 1):
                    idx = i - k
                    if idx < 52:
                        break