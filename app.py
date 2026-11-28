import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="BTC 51 EMA Strategy", layout="centered")
st.title("BTC/USDT - 51 EMA Strategy (KuCoin)")
st.caption("1H Trend Filter + 15M Entry | SL: 400 pts | Target: 800 pts")

@st.cache_data(ttl=20)
def fetch_kucoin_klines(timeframe="15min", limit=100):
    # KuCoin uses '15min' and '1hour'
    url = "https://api.kucoin.com/api/v1/market/candles"
    params = {"symbol": "BTC-USDT", "type": timeframe}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    payload = resp.json()
    raw = payload.get("data", [])
    if not raw:
        raise RuntimeError("KuCoin returned empty candle data")

    # KuCoin returns newest first: [time, open, close, high, low, volume, turnover]
    df = pd.DataFrame(raw, columns=["timestamp", "open", "close", "high", "low", "volume", "turnover"])
    df = df.iloc[::-1].reset_index(drop=True)  # Oldest to newest
    df = df.tail(limit).reset_index(drop=True)

    for col in ["open", "close", "high", "low", "volume"]:
        df[col] = df[col].astype(float)

    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df

try:
    df_1h = fetch_kucoin_klines("1hour", 100)
    df_15m = fetch_kucoin_klines("15min", 100)

    last_1h = df_1h.iloc[-2]
    current_price = df_15m.iloc[-1]["close"]

    if last_1h["close"] > last_1h["ema51"]:
        trend = "UPTREND"
        trend_color = "green"
    else:
        trend = "DOWNTREND"
        trend_color = "red"

    prev_15m = df_15m.iloc[-2]
    curr_15m = df_15m.iloc[-1]

    col1, col2, col3 = st.columns(3)
    col1.metric("Live BTC Price", f"${current_price:,.1f}")
    col2.metric("1H 51 EMA", f"${last_1h['ema51']:,.1f}")
    col3.metric("15M 51 EMA", f"${curr_15m['ema51']:,.1f}")

    st.markdown(f"### 1H Trend: :{trend_color}[**{trend}**]")
    st.divider()

    is_prev_red = prev_15m["close"] < prev_15m["open"]
    is_prev_green = prev_15m["close"] > prev_15m["open"]
    prev_below_ema = (prev_15m["open"] < prev_15m["ema51"]) and (prev_15m["close"] < prev_15m["ema51"])
    prev_above_ema = (prev_15m["open"] > prev_15m["ema51"]) and (prev_15m["close"] > prev_15m["ema51"])

    signal = "WAIT (No Setup)"
    entry_price = None
    sl_price = None
    tg_price = None

    if trend == "UPTREND":
        if is_prev_red and prev_below_ema:
            trigger_high = prev_15m["high"]
            if curr_15m["high"] > trigger_high:
                signal = "BUY SIGNAL ACTIVE"
                entry_price = trigger_high
                sl_price = entry_price - 400
                tg_price = entry_price + 800
            else:
                signal = f"SETUP READY: Buy above ${trigger_high:,.1f}"
        else:
            signal = "WAIT: Looking for Red candle below 15m 51 EMA"
    else:
        if is_prev_green and prev_above_ema:
            trigger_low = prev_15m["low"]
            if curr_15m["low"] < trigger_low:
                signal = "SELL SIGNAL ACTIVE"
                entry_price = trigger_low
                sl_price = entry_price + 400
                tg_price = entry_price - 800
            else:
                signal = f"SETUP READY: Sell below ${trigger_low:,.1f}"
        else:
            signal = "WAIT: Looking for Green candle above 15m 51 EMA"

    if "ACTIVE" in signal:
        st.success(f"### {signal}")
        c1, c2, c3 = st.columns(3)
        c1.metric("Entry Price", f"${entry_price:,.1f}")
        c2.metric("Stop Loss (400 pt)", f"${sl_price:,.1f}")
        c3.metric("Target (800 pt)", f"${tg_price:,.1f}")
    elif "READY" in signal:
        st.warning(f"### {signal}")
    else:
        st.info(f"### {signal}")

    if st.button("Refresh Live Data"):
        st.rerun()

except Exception as e:
    st.error(f"Error: {e}")
import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="ETH 51 EMA Strategy", layout="centered")
st.title("ETH/USDT - 51 EMA Strategy (KuCoin)")
st.caption("1H Trend Filter + 15M Entry | SL: 20 pts | Target: 40 pts")

SL_POINTS = 20.0
TG_POINTS = 40.0

@st.cache_data(ttl=20)
def fetch_kucoin_klines(timeframe="15min", limit=100):
    url = "https://api.kucoin.com/api/v1/market/candles"
    params = {"symbol": "ETH-USDT", "type": timeframe}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    payload = resp.json()
    raw = payload.get("data", [])
    if not raw:
        raise RuntimeError("KuCoin returned empty candle data")

    df = pd.DataFrame(raw, columns=["timestamp", "open", "close", "high", "low", "volume", "turnover"])
    df = df.iloc[::-1].reset_index(drop=True)
    df = df.tail(limit).reset_index(drop=True)

    for col in ["open", "close", "high", "low", "volume"]:
        df[col] = df[col].astype(float)

    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df

try:
    df_1h = fetch_kucoin_klines("1hour", 100)
    df_15m = fetch_kucoin_klines("15min", 100)

    last_1h = df_1h.iloc[-2]
    current_price = df_15m.iloc[-1]["close"]

    if last_1h["close"] > last_1h["ema51"]:
        trend = "UPTREND"
        trend_color = "green"
    else:
        trend = "DOWNTREND"
        trend_color = "red"

    prev_15m = df_15m.iloc[-2]
    curr_15m = df_15m.iloc[-1]

    col1, col2, col3 = st.columns(3)
    col1.metric("Live ETH Price", f"${current_price:,.2f}")
    col2.metric("1H 51 EMA", f"${last_1h['ema51']:,.2f}")
    col3.metric("15M 51 EMA", f"${curr_15m['ema51']:,.2f}")

    st.markdown(f"### 1H Trend: :{trend_color}[**{trend}**]")
    st.divider()

    is_prev_red = prev_15m["close"] < prev_15m["open"]
    is_prev_green = prev_15m["close"] > prev_15m["open"]
    prev_below_ema = (prev_15m["open"] < prev_15m["ema51"]) and (prev_15m["close"] < prev_15m["ema51"])
    prev_above_ema = (prev_15m["open"] > prev_15m["ema51"]) and (prev_15m["close"] > prev_15m["ema51"])

    signal = "WAIT (No Setup)"
    entry_price = None
    sl_price = None
    tg_price = None

    if trend == "UPTREND":
        if is_prev_red and prev_below_ema:
            trigger_high = prev_15m["high"]
            if curr_15m["high"] > trigger_high:
                signal = "BUY SIGNAL ACTIVE"
                entry_price = trigger_high
                sl_price = entry_price - SL_POINTS
                tg_price = entry_price + TG_POINTS
            else:
                signal = f"SETUP READY: Buy above ${trigger_high:,.2f}"
        else:
            signal = "WAIT: Looking for Red candle below 15m 51 EMA"
    else:
        if is_prev_green and prev_above_ema:
            trigger_low = prev_15m["low"]
            if curr_15m["low"] < trigger_low:
                signal = "SELL SIGNAL ACTIVE"
                entry_price = trigger_low
                sl_price = entry_price + SL_POINTS
                tg_price = entry_price - TG_POINTS
            else:
                signal = f"SETUP READY: Sell below ${trigger_low:,.2f}"
        else:
            signal = "WAIT: Looking for Green candle above 15m 51 EMA"

    if "ACTIVE" in signal:
        st.success(f"### {signal}")
        c1, c2, c3 = st.columns(3)
        c1.metric("Entry Price", f"${entry_price:,.2f}")
        c2.metric(f"Stop Loss ({SL_POINTS:g} pt)", f"${sl_price:,.2f}")
        c3.metric(f"Target ({TG_POINTS:g} pt)", f"${tg_price:,.2f}")
    elif "READY" in signal:
        st.warning(f"### {signal}")
    else:
        st.info(f"### {signal}")

    if st.button("Refresh Live Data"):
        st.rerun()

except Exception as e:
    st.error(f"Error: {e}")