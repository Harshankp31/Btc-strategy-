import time
import streamlit as st
import requests
import pandas as pd
import plotly.graph_objects as go

st.set_page_config(page_title="ETH 51 EMA Chart & Execution", layout="wide")
st.title("ETH 51 EMA — Chart & Trade Execution")

c1, c2, c3 = st.columns(3)
with c1:
    coin = st.selectbox("Pair", ["ETH-USDT", "BTC-USDT"])
with c2:
    trend_source = st.selectbox("Trend Filter", ["15M 51 EMA Slope/Price", "1H 51 EMA"])
with c3:
    lookback_candles = st.slider("Setup Lookback (15m candles)", 1, 4, 2)

if coin == "ETH-USDT":
    SL_PTS = 20.0
    TG_PTS = 40.0
else:
    SL_PTS = 400.0
    TG_PTS = 800.0

st.caption(f"Pair: {coin} | Stop Loss: {SL_PTS:g} pts | Target: {TG_PTS:g} pts")


@st.cache_data(ttl=120)
def fetch_kucoin_extended(symbol, timeframe="15min", batches=4):
    url = "https://api.kucoin.com/api/v1/market/candles"
    all_rows = []
    end_at = int(time.time())

    for _ in range(batches):
        params = {"symbol": symbol, "type": timeframe, "endAt": end_at}
        resp = requests.get(url, params=params, timeout=15)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
        if not raw:
            break
        all_rows.extend(raw)
        end_at = int(raw[-1][0]) - 1

    if not all_rows:
        raise RuntimeError("KuCoin returned empty data")

    df = pd.DataFrame(
        all_rows,
        columns=["timestamp", "open", "close", "high", "low", "volume", "turnover"],
    )
    df["timestamp"] = pd.to_numeric(df["timestamp"])
    df = df.drop_duplicates(subset=["timestamp"]).sort_values("timestamp").reset_index(drop=True)

    for col in ["open", "close", "high", "low", "volume"]:
        df[col] = df[col].astype(float)

    df["dt"] = pd.to_datetime(df["timestamp"], unit="s")
    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df


try:
    df_15m = fetch_kucoin_extended(coin, "15min", batches=4)
    df_1h = fetch_kucoin_extended(coin, "1hour", batches=2)

    trades = []
    in_trade = False
    side = None
    entry = sl = tg = 0.0
    entry_time = None

    for i in range(55, len(df_15m)):
        row = df_15m.iloc[i]
        prev = df_15m.iloc[i - 1]

        if trend_source == "1H 51 EMA":
            past_1h = df_1h[df_1h["timestamp"] <= (row["timestamp"] - 3600)]
            if len(past_1h) < 52:
                continue
            h1 = past_1h.iloc[-1]
            is_down = h1["close"] < h1["ema51"]
            is_up = h1["close"] > h1["ema51"]
        else:
            is_down = prev["close"] < prev["ema51"] or (prev["high"] >= prev["ema51"] and row["close"] < prev["ema51"])
            is_up = prev["close"] > prev["ema51"] or (prev["low"] <= prev["ema51"] and row["close"] > prev["ema51"])

        if in_trade:
            if side == "BUY":
                if row["low"] <= sl:
                    trades.append({
                        "Entry Time": entry_time,
                        "Exit Time": row["dt"],
                        "Side": "BUY",
                        "Entry": round(entry, 2),
                        "SL": round(sl, 2),
                        "Target": round(tg, 2),
                        "Outcome": "SL HIT",
                        "Points": -SL_PTS,
                    })
                    in_trade = False
                elif row["high"] >= tg:
                    trades.append({
                        "Entry Time": entry_time,
                        "Exit Time": row["dt"],
                        "Side": "BUY",
                        "Entry": round(entry, 2),
                        "SL": round(sl, 2),
                        "Target": round(tg, 2),
                        "Outcome": "TARGET HIT",
                        "Points": TG_PTS,
                    })
                    in_trade = False
            elif side == "SELL":
                if row["high"] >= sl:
                    trades.append({
                        "Entry Time": entry_time,
                        "Exit Time": row["dt"],
                        "Side": "SELL",
                        "Entry": round(entry, 2),
                        "SL": round(sl, 2),
                        "Target": round(tg, 2),
                        "Outcome": "SL HIT",
                        "Points": -SL_PTS,
                    })
                    in_trade = False
                elif row["low"] <= tg:
                    trades.append({
                        "Entry Time": entry_time,
                        "Exit Time": row["dt"],
                        "Side": "SELL",
                        "Entry": round(entry, 2),
                        "SL": round(sl, 2),
                        "Target": round(tg, 2),
                        "Outcome": "TARGET HIT",
                        "Points": TG_PTS,
                    })
                    in_trade = False
        else:
            # Look for pullback near 51 EMA followed by high/low breakout
            for k in range(1, lookback_candles + 1):
                if i - k < 52:
                    break
                ref = df_15m.iloc[i - k]
                near_or_cross_ema = (abs(ref["high"] - ref["ema51"]) <= SL_PTS) or (abs(ref["low"] - ref["ema51"]) <= SL_PTS)

                if is_up and near_or_cross_ema and (ref["close"] < ref["open"]) and (row["high"] > ref["high"]):
                    in_trade = True
                    side = "BUY"
                    entry = ref["high"]
                    sl = entry - SL_PTS
                    tg = entry + TG_PTS
                    entry_time = row["dt"]
                    break
                elif is_down and near_or_cross_ema and (ref["close"] > ref["open"]) and (row["low"] < ref["low"]):
                    in_trade = True
                    side = "SELL"
                    entry = ref["low"]
                    sl = entry + SL_PTS
                    tg = entry - TG_PTS
                    entry_time = row["dt"]
                    break

    # --- CHART WITH 51 EMA & EXECUTION MARKERS ---
    chart_df = df_15m.tail(220).copy()
    fig = go.Figure()

    fig.add_trace(
        go.Candlestick(
            x=chart_df["dt"],
            open=chart_df["open"],
            high=chart_df["high"],
            low=chart_df["low"],
            close=chart_df["close"],
            name="15m Candles",
        )
    )

    fig.add_trace(
        go.Scatter(
            x=chart_df["dt"],
            y=chart_df["ema51"],
            mode="lines",
            name="51 EMA",
            line=dict(color="#2962FF", width=2),
        )
    )

    if trades:
        res_df = pd.DataFrame(trades)
        vis = res_df[res_df["Entry Time"] >= chart_df["dt"].iloc[0]]
        buys = vis[vis["Side"] == "BUY"]
        sells = vis[vis["Side"] == "SELL"]

        if not buys.empty:
            fig.add_trace(
                go.Scatter(
                    x=buys["Entry Time"],
                    y=buys["Entry"],
                    mode="markers",
                    name="BUY Entry",
                    marker=dict(symbol="triangle-up", size=12, color="#00E676"),
                )
            )
        if not sells.empty:
            fig.add_trace(
                go.Scatter(
                    x=sells["Entry Time"],
                    y=sells["Entry"],
                    mode="markers",
                    name="SELL Entry",
                    marker=dict(symbol="triangle-down", size=12, color="#FF1744"),
                )
            )

    fig.update_layout(
        height=470,
        xaxis_rangeslider_visible=False,
        template="plotly_dark",
        margin=dict(l=10, r=10, t=30, b=10),
    )
    st.plotly_chart(fig, use_container_width=True)

    # --- EXECUTION TABLE ---
    st.subheader("Trade Execution Log")
    if trades:
        res_df = pd.DataFrame(trades)
        total = len(res_df)
        wins = len(res_df[res_df["Outcome"] == "TARGET HIT"])
        losses = len(res_df[res_df["Outcome"] == "SL HIT"])
        win_rate = (wins / total) * 100
        net_pts = res_df["Points"].sum()

        k1, k2, k3, k4 = st.columns(4)
        k1.metric("Total Trades", total)
        k2.metric("Target / SL", f"{wins} / {losses}")
        k3.metric("Win Rate", f"{win_rate:.1f}%")
        k4.metric("Net Points", f"{net_pts:+,.1f}")

        st.dataframe(res_df.iloc[::-1], use_container_width=True)
    else:
        st.info("No trades found for the selected filter. Try changing Trend Filter or Setup Lookback.")

    if st.button("Refresh Data"):
        st.cache_data.clear()
        st.rerun()

except Exception as e:
    st.error(f"Error: {e}")