import io
import zipfile
from datetime import datetime, timezone
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="5-Year 51 EMA Backtest", layout="wide")
st.title("51 EMA Strategy — Multi-Year Backtest (Up to 5 Years)")

c1, c2, c3, c4 = st.columns(4)
with c1:
    pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
with c2:
    years = st.selectbox("Backtest Period", [1, 2, 3, 5], index=3)
with c3:
    trend_source = st.selectbox("Trend Filter", ["15M 51 EMA Slope/Price", "1H 51 EMA"])
with c4:
    lookback_candles = st.slider("Setup Lookback (candles)", 1, 4, 2)

SL_PTS, TG_PTS = (20.0, 40.0) if pair == "ETHUSDT" else (400.0, 800.0)
st.caption(f"Pair: {pair} | Period: {years} Year(s) | SL: {SL_PTS:g} pts | Target: {TG_PTS:g} pts")


def get_month_list(num_years):
    now = datetime.now(timezone.utc)
    months = []
    y, m = now.year, now.month
    total_months = num_years * 12
    for _ in range(total_months):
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
    # Handle microsecond timestamps (2025+) vs millisecond timestamps
    df["ts_sec"] = df["open_time"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
    df = df.drop_duplicates(subset=["ts_sec"]).sort_values("ts_sec").reset_index(drop=True)

    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)

    df["dt"] = pd.to_datetime(df["ts_sec"], unit="s")
    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df


if st.button("Run 5-Year Backtest", type="primary"):
    with st.spinner(f"Downloading & processing {years} year(s) of 15m candles... Please wait 15-30 seconds."):
        try:
            df_15m = fetch_binance_archive_15m(pair, years)

            # Build 1H candles from 15m data for fast alignment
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
            h1_keys = df_15m["dt"].dt.floor("h").values

            trades = []
            in_trade = False
            side = None
            entry = sl = tg = 0.0
            entry_time = None

            for i in range(55, len(df_15m)):
                if in_trade:
                    if side == "BUY":
                        if lows[i] <= sl:
                            trades.append({"Entry Time": entry_time, "Exit Time": dts[i], "Side": "BUY", "Entry": round(entry, 2), "Outcome": "SL HIT", "Points": -SL_PTS})
                            in_trade = False
                        elif highs[i] >= tg:
                            trades.append({"Entry Time": entry_time, "Exit Time": dts[i], "Side": "BUY", "Entry": round(entry, 2), "Outcome": "TARGET HIT", "Points": TG_PTS})
                            in_trade = False
                    elif side == "SELL":
                        if highs[i] >= sl:
                            trades.append({"Entry Time": entry_time, "Exit Time": dts[i], "Side": "SELL", "Entry": round(entry, 2), "Outcome": "SL HIT", "Points": -SL_PTS})
                            in_trade = False
                        elif lows[i] <= tg:
                            trades.append({"Entry Time": entry_time, "Exit Time": dts[i], "Side": "SELL", "Entry": round(entry, 2), "Outcome": "TARGET HIT", "Points": TG_PTS})
                            in_trade = False
                else:
                    if trend_source == "1H 51 EMA":
                        h1_up = h1_trend_map.get(pd.Timestamp(h1_keys[i]))
                        if h1_up is None:
                            continue
                        is_up = bool(h1_up)
                        is_down = not is_up
                    else:
                        is_down = closes[i - 1] < emas[i - 1] or (highs[i - 1] >= emas[i - 1] and closes[i] < emas[i])
                        is_up = closes[i - 1] > emas[i - 1] or (lows[i - 1] <= emas[i - 1] and closes[i] > emas[i])

                    for k in range(1, lookback_candles + 1):
                        idx = i - k
                        if idx < 52:
                            break
                        near_ema = (abs(highs[idx] - emas[idx]) <= SL_PTS) or (abs(lows[idx] - emas[idx]) <= SL_PTS)

                        if is_up and near_ema and (closes[idx] < opens[idx]) and (highs[i] > highs[idx]):
                            in_trade = True
                            side = "BUY"
                            entry = highs[idx]
                            sl = entry - SL_PTS
                            tg = entry + TG_PTS
                            entry_time = dts[i]
                            break
                        elif is_down and near_ema and (closes[idx] > opens[idx]) and (lows[i] < lows[idx]):
                            in_trade = True
                            side = "SELL"
                            entry = lows[idx]
                            sl = entry + SL_PTS
                            tg = entry - TG_PTS
                            entry_time = dts[i]
                            break

            st.success(f"Analyzed {len(df_15m):,} candles ({df_15m['dt'].iloc[0].strftime('%Y-%m-%d')} to {df_15m['dt'].iloc[-1].strftime('%Y-%m-%d')})")

            if trades:
                res_df = pd.DataFrame(trades)
                res_df["Year"] = pd.to_datetime(res_df["Entry Time"]).dt.year
                res_df["Cum Points"] = res_df["Points"].cumsum()

                total = len(res_df)
                wins = len(res_df[res_df["Outcome"] == "TARGET HIT"])
                losses = len(res_df[res_df["Outcome"] == "SL HIT"])
                win_rate = (wins / total) * 100
                net_pts = res_df["Points"].sum()

                k1, k2, k3, k4 = st.columns(4)
                k1.metric("Total Trades", f"{total:,}")
                k2.metric("Target / SL", f"{wins} / {losses}")
                k3.metric("Win Rate", f"{win_rate:.1f}%")
                k4.metric("Net Points", f"{net_pts:+,.1f}")

                st.subheader("Equity Curve (Cumulative Points)")
                st.line_chart(res_df.set_index("Entry Time")["Cum Points"])

                st.subheader("Year-by-Year Breakdown")
                yearly = (
                    res_df.groupby("Year")
                    .agg(
                        Trades=("Points", "count"),
                        Wins=("Outcome", lambda s: (s == "TARGET HIT").sum()),
                        Losses=("Outcome", lambda s: (s == "SL HIT").sum()),
                        Net_Points=("Points", "sum"),
                    )
                    .reset_index()
                )
                yearly["Win Rate %"] = (yearly["Wins"] / yearly["Trades"] * 100).round(1)
                st.dataframe(yearly, use_container_width=True)

                st.subheader("Recent 200 Trades")
                st.dataframe(res_df.tail(200).iloc[::-1], use_container_width=True)
            else:
                st.warning("No trades matched the selected rules.")

        except Exception as e:
            st.error(f"Error: {e}")