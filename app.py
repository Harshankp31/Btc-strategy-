import time
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="51 EMA Live + Backtest", layout="centered")
st.title("51 EMA Strategy - Live & Backtest")

coin = st.selectbox("Select Pair", ["BTC-USDT", "ETH-USDT"])
if coin == "BTC-USDT":
    SL_PTS = 400.0
    TG_PTS = 800.0
else:
    SL_PTS = 20.0
    TG_PTS = 40.0

st.caption(f"1H Trend + 15M 51 EMA Entry | SL: {SL_PTS:g} pts | Target: {TG_PTS:g} pts")


@st.cache_data(ttl=120)
def fetch_kucoin_extended(symbol, timeframe="15min", batches=3):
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
        oldest_ts = int(raw[-1][0])
        end_at = oldest_ts - 1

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
    df_1h = fetch_kucoin_extended(coin, "1hour", batches=2)
    df_15m = fetch_kucoin_extended(coin, "15min", batches=3)

    tab1, tab2 = st.tabs(["Live Signal", "Backtest Report"])

    with tab1:
        last_1h = df_1h.iloc[-2]
        current_price = df_15m.iloc[-1]["close"]
        trend = "UPTREND" if last_1h["close"] > last_1h["ema51"] else "DOWNTREND"
        trend_color = "green" if trend == "UPTREND" else "red"

        prev_15m = df_15m.iloc[-2]
        curr_15m = df_15m.iloc[-1]

        c1, c2, c3 = st.columns(3)
        c1.metric("Live Price", f"${current_price:,.2f}")
        c2.metric("1H 51 EMA", f"${last_1h['ema51']:,.2f}")
        c3.metric("15M 51 EMA", f"${curr_15m['ema51']:,.2f}")

        st.markdown(f"### 1H Trend: :{trend_color}[**{trend}**]")

        is_prev_red = prev_15m["close"] < prev_15m["open"]
        is_prev_green = prev_15m["close"] > prev_15m["open"]
        touch_or_below = (prev_15m["close"] < prev_15m["ema51"]) or (prev_15m["low"] <= prev_15m["ema51"])
        touch_or_above = (prev_15m["close"] > prev_15m["ema51"]) or (prev_15m["high"] >= prev_15m["ema51"])

        if trend == "UPTREND" and is_prev_red and touch_or_below:
            trig = prev_15m["high"]
            if curr_15m["high"] > trig:
                st.success(f"BUY ACTIVE @ ${trig:,.2f} | SL: ${trig - SL_PTS:,.2f} | TG: ${trig + TG_PTS:,.2f}")
            else:
                st.warning(f"SETUP READY: Buy above ${trig:,.2f} | SL: ${trig - SL_PTS:,.2f} | TG: ${trig + TG_PTS:,.2f}")
        elif trend == "DOWNTREND" and is_prev_green and touch_or_above:
            trig = prev_15m["low"]
            if curr_15m["low"] < trig:
                st.success(f"SELL ACTIVE @ ${trig:,.2f} | SL: ${trig + SL_PTS:,.2f} | TG: ${trig - TG_PTS:,.2f}")
            else:
                st.warning(f"SETUP READY: Sell below ${trig:,.2f} | SL: ${trig + SL_PTS:,.2f} | TG: ${trig - TG_PTS:,.2f}")
        else:
            st.info("WAIT: No valid setup on last closed 15m candle.")

        if st.button("Refresh Live Data"):
            st.cache_data.clear()
            st.rerun()

    with tab2:
        trades = []
        in_trade = False
        side = None
        entry = sl = tg = 0.0
        entry_time = None

        for i in range(55, len(df_15m)):
            row = df_15m.iloc[i]
            prev = df_15m.iloc[i - 1]

            past_1h = df_1h[df_1h["timestamp"] <= (row["timestamp"] - 3600)]
            if len(past_1h) < 52:
                continue
            h1 = past_1h.iloc[-1]
            h1_trend = "UP" if h1["close"] > h1["ema51"] else "DOWN"

            if in_trade:
                if side == "BUY":
                    if row["low"] <= sl:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": entry, "Result": "SL", "Points": -SL_PTS})
                        in_trade = False
                    elif row["high"] >= tg:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": entry, "Result": "TARGET", "Points": TG_PTS})
                        in_trade = False
                elif side == "SELL":
                    if row["high"] >= sl:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": entry, "Result": "SL", "Points": -SL_PTS})
                        in_trade = False
                    elif row["low"] <= tg:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": entry, "Result": "TARGET", "Points": TG_PTS})
                        in_trade = False
            else:
                prev_red = prev["close"] < prev["open"]
                prev_green = prev["close"] > prev["open"]
                bt_cond_buy = (prev["close"] < prev["ema51"]) or (prev["low"] <= prev["ema51"])
                bt_cond_sell = (prev["close"] > prev["ema51"]) or (prev["high"] >= prev["ema51"])

                if h1_trend == "UP" and prev_red and bt_cond_buy and row["high"] > prev["high"]:
                    in_trade = True
                    side = "BUY"
                    entry = prev["high"]
                    sl = entry - SL_PTS
                    tg = entry + TG_PTS
                    entry_time = row["dt"]
                elif h1_trend == "DOWN" and prev_green and bt_cond_sell and row["low"] < prev["low"]:
                    in_trade = True
                    side = "SELL"
                    entry = prev["low"]
                    sl = entry + SL_PTS
                    tg = entry - TG_PTS
                    entry_time = row["dt"]

        days_span = (df_15m["dt"].iloc[-1] - df_15m["dt"].iloc[0]).days
        st.caption(f"Analyzed {len(df_15m)} candles (~{days_span} days) | 1H candles: {len(df_1h)}")

        if in_trade:
            st.info(f"1 Open Trade currently running: {side} @ ${entry:,.2f} (Entered: {entry_time})")

        if trades:
            res_df = pd.DataFrame(trades)
            total_trades = len(res_df)
            wins = len(res_df[res_df["Result"] == "TARGET"])
            losses = len(res_df[res_df["Result"] == "SL"])
            win_rate = (wins / total_trades) * 100
            net_points = res_df["Points"].sum()

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Completed Trades", total_trades)
            m2.metric("Target / SL", f"{wins} / {losses}")
            m3.metric("Win Rate", f"{win_rate:.1f}%")
            m4.metric("Net Points", f"{net_points:+,.1f}")

            st.dataframe(res_df.iloc[::-1], use_container_width=True)
        else:
            st.warning("No completed trades found yet.")

except Exception as e:
    st.error(f"Error: {e}")