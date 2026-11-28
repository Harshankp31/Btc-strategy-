import io
import zipfile
from datetime import datetime, timezone
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="5-Year 51 EMA Daily Breakdown", layout="wide")
st.title("51 EMA Strategy — Backtest with Best TP & Worst SL Days")

c1, c2, c3, c4 = st.columns(4)
with c1:
    pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
with c2:
    years = st.selectbox("Backtest Period", [1, 2, 3, 5], index=3)
with c3:
    trend_source = st.selectbox("Trend Filter", ["15M 51 EMA Slope/Price", "1H 51 EMA"])
with c4:
    lookback_candles = st.slider("Setup Lookback (candles)", 1, 4, 3)

if pair == "ETHUSDT":
    SL_PTS, TG_PTS = 20.0, 40.0
    def_max_sl, def_max_tp = 60.0, 80.0
else:
    SL_PTS, TG_PTS = 400.0, 800.0
    def_max_sl, def_max_tp = 1200.0, 1600.0

st.subheader("Daily Risk & Trade Controls")
d1, d2, d3 = st.columns(3)
with d1:
    max_daily_sl_pts = st.number_input("Max SL Points / Day", min_value=0.0, value=def_max_sl, step=SL_PTS)
with d2:
    max_daily_tp_pts = st.number_input("Max Target Points / Day", min_value=0.0, value=def_max_tp, step=TG_PTS)
with d3:
    max_trades_per_day = st.number_input("Max Trades / Day", min_value=1, max_value=30, value=3, step=1)

st.caption(
    f"Pair: {pair} | Per Trade SL/TG: {SL_PTS:g}/{TG_PTS:g} pts | "
    f"Daily Cap → Max SL: {max_daily_sl_pts:g} pts, Max TP: {max_daily_tp_pts:g} pts, Max Trades: {max_trades_per_day}"
)


def get_month_list(num_years):
    now = datetime.now(timezone.utc)
    months = []
    y, m = now.year, now.month
    for _ in range(num_years * 12):
        m -= 1
        if m == 0:
            m = 12
            y -= 1
        months.append(f"{y}-{m:02d}")
    return sorted(months)


@st.cache_data(ttl=3600, show_spinner=False)
def fetch_binance_archive_15m(symbol, num_years):
    months = get_month_list(num_years)
    frames = []
    base_url = f"https://data.binance.vision/data/spot/monthly/klines/{symbol}/15m"

    for ym in months:
        url = f"{base_url}/{symbol}-15m-{ym}.zip"
        try:
            resp = requests.get(url, timeout=15)
            if resp.status_code != 200:
                continue
            with zipfile.ZipFile(io.BytesIO(resp.content)) as zf:
                csv_name = zf.namelist()[0]
                with zf.open(csv_name) as f:
                    df_m = pd.read_csv(
                        f,
                        header=None,
                        usecols=[0, 1, 2, 3, 4, 5],
                        names=["open_time", "open", "high", "low", "close", "volume"],
                    )
                    frames.append(df_m)
        except Exception:
            continue

    if not frames:
        raise RuntimeError("Historical archive data could not be downloaded.")

    df = pd.concat(frames, ignore_index=True)
    df["open_time"] = pd.to_numeric(df["open_time"])
    df["ts_sec"] = df["open_time"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
    df = df.drop_duplicates(subset=["ts_sec"]).sort_values("ts_sec").reset_index(drop=True)

    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)

    df["dt"] = pd.to_datetime(df["ts_sec"], unit="s")
    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df


if st.button("Run Backtest & Daily Analysis", type="primary"):
    with st.spinner(f"Processing {years} year(s) of {pair} 15m data..."):
        try:
            df_15m = fetch_binance_archive_15m(pair, years)

            df_1h = (
                df_15m.set_index("dt")
                .resample("1h")
                .agg({"open": "first", "high": "max", "low": "min", "close": "last"})
                .dropna()
                .reset_index()
            )
            df_1h["ema51"] = df_1h["close"].ewm(span=51, adjust=False).mean()
            df_1h["h1_up"] = df_1h["close"] > df_1h["ema51"]
            h1_trend_map = df_1h.set_index("dt")["h1_up"].shift(1).to_dict()

            opens = df_15m["open"].values
            highs = df_15m["high"].values
            lows = df_15m["low"].values
            closes = df_15m["close"].values
            emas = df_15m["ema51"].values
            dts = df_15m["dt"].values
            dates = pd.to_datetime(dts).date
            h1_keys = df_15m["dt"].dt.floor("h").values

            trades = []
            in_trade = False
            side = None
            entry = sl = tg = 0.0
            entry_time = None
            entry_date = None

            cur_day = None
            day_trades = 0
            day_sl_pts = 0.0
            day_tp_pts = 0.0

            for i in range(55, len(df_15m)):
                d = dates[i]
                if d != cur_day:
                    cur_day = d
                    day_trades = 0
                    day_sl_pts = 0.0
                    day_tp_pts = 0.0

                if in_trade:
                    if side == "BUY":
                        if lows[i] <= sl:
                            trades.append({
                                "Date": entry_date,
                                "Entry Time": entry_time,
                                "Exit Time": dts[i],
                                "Side": "BUY",
                                "Entry": round(entry, 2),
                                "Outcome": "SL HIT",
                                "Points": -SL_PTS,
                            })
                            if entry_date == cur_day:
                                day_sl_pts += SL_PTS
                            in_trade = False
                        elif highs[i] >= tg:
                            trades.append({
                                "Date": entry_date,
                                "Entry Time": entry_time,
                                "Exit Time": dts[i],
                                "Side": "BUY",
                                "Entry": round(entry, 2),
                                "Outcome": "TARGET HIT",
                                "Points": TG_PTS,
                            })
                            if entry_date == cur_day:
                                day_tp_pts += TG_PTS
                            in_trade = False
                    elif side == "SELL":
                        if highs[i] >= sl:
                            trades.append({
                                "Date": entry_date,
                                "Entry Time": entry_time,
                                "Exit Time": dts[i],
                                "Side": "SELL",
                                "Entry": round(entry, 2),
                                "Outcome": "SL HIT",
                                "Points": -SL_PTS,
                            })
                            if entry_date == cur_day:
                                day_sl_pts += SL_PTS
                            in_trade = False
                        elif lows