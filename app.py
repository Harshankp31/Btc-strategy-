import time
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="ETH 51 EMA & Execution", layout="wide")
st.title("ETH 51 EMA — Chart & Trade Execution")

c1, c2, c3 = st.columns(3)
with c1:
    coin = st.selectbox("Pair", ["ETH-USDT", "BTC-USDT"])
with c2:
    trend_source = st.selectbox("Trend Filter", ["15M 51 EMA Slope/Price", "1H 51 EMA"])
with c3:
    lookback_candles = st.slider("Setup Lookback (15m candles)", 1, 4, 2)

SL_PTS, TG_PTS = (20.0, 40.0) if coin == "ETH-USDT" else (400.0, 800.0)
st.caption(f"Pair: {coin} | SL: {SL_PTS:g} pts | Target: {TG_PTS:g} pts")


@st.cache_data(ttl=120)
def fetch_kucoin_extended(symbol, timeframe="15min", batches=4):
    url = "https://api.kucoin.com/api/v1/market/candles"
    all_rows = []
    end_at = int(time.time())

    for _ in range(batches):
        resp = requests.get(url, params={"symbol": symbol, "type": timeframe, "endAt": end_at}, timeout=15)
        resp.raise_for_status()
        raw = resp.json().get("data", [])
        if not raw:
            break
        all_rows.extend(raw)
        end_at = int(raw[-1][0]) - 1

    if not all_rows:
        raise RuntimeError("KuCoin returned empty data")

    df = pd.DataFrame(all_rows, columns=["timestamp", "open", "close", "high", "low", "volume", "turnover"])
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
                    trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": round(entry, 2), "SL": round(sl, 2), "Target": round(tg, 2), "Outcome": "SL HIT", "Points": -SL_PTS})
                    in_trade = False
                elif row["high"] >= tg:
                    trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": round(entry, 2), "SL": round(sl, 2), "Target": round(tg, 2), "Outcome": "TARGET HIT", "Points": TG_PTS})
                    in_trade = False
            elif side == "SELL":
                if row["high"] >= sl:
                    trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": round(entry, 2), "SL": round(sl, 2), "Target": round(tg, 2), "Outcome": "SL HIT", "Points": -SL_PTS})
                    in_trade = False
                elif row["low"] <= tg:
                    trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": round(entry, 2), "SL": round(sl, 2), "Target": round(tg, 2), "Outcome": "TARGET HIT", "Points": TG_PTS})
                    in_trade = False
        else:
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

    st.subheader("15m Close vs 51 EMA")
    chart_df = df_15m.tail(200).set_index("dt")[["close", "ema51"]]
    st.line_chart(chart_df)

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
        st.info("No trades found for the selected filter.")

except Exception as e:
    st.error(f"Error: {e}")