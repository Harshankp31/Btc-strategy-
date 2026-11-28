import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="BTC 51 EMA Strategy", layout="centered")

st.title("BTC/USDT Futures - 51 EMA Strategy")
st.caption("1H Trend Filter + 15M Entry | SL: 400 pts | Target: 800 pts")

@st.cache_data(ttl=15)
def fetch_binance_klines(symbol="BTCUSDT", interval="15m", limit=100):
    url = "https://fapi.binance.com/fapi/v1/klines"
    params = {"symbol": symbol, "interval": interval, "limit": limit}
    resp = requests.get(url, params=params, timeout=10)
    resp.raise_for_status()
    data = resp.json()
    
    df = pd.DataFrame(data, columns=[
        "timestamp", "open", "high", "low", "close", "volume",
        "close_time", "quote_av", "trades", "tb_base_av", "tb_quote_av", "ignore"
    ])
    for col in ["open", "high", "low", "close", "volume"]:
        df[col] = df[col].astype(float)
    df["ema51"] = df["close"].ewm(span=51, adjust=False).mean()
    return df

try:
    df_1h = fetch_binance_klines("BTCUSDT", "1h", 100)
    df_15m = fetch_binance_klines("BTCUSDT", "15m", 100)

    # 1H Trend Check (using last closed candle)
    last_1h = df_1h.iloc[-2]
    current_price = df_15m.iloc[-1]["close"]

    if last_1h["close"] > last_1h["ema51"]:
        trend = "UPTREND"
        trend_color = "green"
    else:
        trend = "DOWNTREND"
        trend_color = "red"

    # 15M Candles: [-2] last closed, [-1] current running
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

    elif trend == "DOWNTREND":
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

    with st.expander("Last Closed 15M Candle Details"):
        st.write(f"**Open:** {prev_15m['open']} | **High:** {prev_15m['high']} | **Low:** {prev_15m['low']} | **Close:** {prev_15m['close']}")
        st.write(f"**15m 51 EMA:** {prev_15m['ema51']:.2f}")

    if st.button("Refresh Live Data"):
        st.rerun()

except Exception as e:
    st.error(f"Error fetching data: {e}")
        import streamlit as st
import ccxt
import pandas as pd
import time

st.set_page_config(page_title="BTC 51 EMA Strategy", layout="centered")

st.title("BTC/USDT Futures - 51 EMA Strategy")
st.caption("1H Trend Filter + 15M Entry | SL: 400 pts | Target: 800 pts")

# Binance Futures data fetch (No API key needed for public market data)
@st.cache_data(ttl=15)
def fetch_data():
    exchange = ccxt.binanceusdm()
    
    # 1 Hour Data for Trend
    ohlcv_1h = exchange.fetch_ohlcv('BTC/USDT', timeframe='1h', limit=100)
    df_1h = pd.DataFrame(ohlcv_1h, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df_1h['ema51'] = df_1h['close'].ewm(span=51, adjust=False).mean()
    
    # 15 Min Data for Entry
    ohlcv_15m = exchange.fetch_ohlcv('BTC/USDT', timeframe='15m', limit=100)
    df_15m = pd.DataFrame(ohlcv_15m, columns=['timestamp', 'open', 'high', 'low', 'close', 'volume'])
    df_15m['ema51'] = df_15m['close'].ewm(span=51, adjust=False).mean()
    
    return df_1h, df_15m

try:
    df_1h, df_15m = fetch_data()
    
    # 1H Trend Check (using last closed candle)
    last_1h = df_1h.iloc[-2]
    current_price = df_15m.iloc[-1]['close']
    
    if last_1h['close'] > last_1h['ema51']:
        trend = "UPTREND"
        trend_color = "green"
    else:
        trend = "DOWNTREND"
        trend_color = "red"

    # 15M Candles: [-2] is last closed candle, [-1] is current running candle
    prev_15m = df_15m.iloc[-2]
    curr_15m = df_15m.iloc[-1]
    
    # Display Top Metrics
    col1, col2, col3 = st.columns(3)
    col1.metric("Live BTC Price", f"${current_price:,.1f}")
    col2.metric("1H 51 EMA", f"${last_1h['ema51']:,.1f}")
    col3.metric("15M 51 EMA", f"${curr_15m['ema51']:,.1f}")
    
    st.markdown(f"### 1H Trend: :{trend_color}[**{trend}**]")
    st.divider()

    # Check Strategy Conditions
    is_prev_red = prev_15m['close'] < prev_15m['open']
    is_prev_green = prev_15m['close'] > prev_15m['open']
    
    # Condition for Uptrend Buy:
    # 15m candle below 51 EMA (both open & close or high below 51 EMA) and red candle
    prev_below_ema = (prev_15m['open'] < prev_15m['ema51']) and (prev_15m['close'] < prev_15m['ema51'])
    
    # Condition for Downtrend Sell:
    # 15m candle above 51 EMA and green candle
    prev_above_ema = (prev_15m['open'] > prev_15m['ema51']) and (prev_15m['close'] > prev_15m['ema51'])

    signal = "WAIT (No Setup)"
    entry_price = None
    sl_price = None
    tg_price = None

    if trend == "UPTREND":
        if is_prev_red and prev_below_ema:
            trigger_high = prev_15m['high']
            if curr_15m['high'] > trigger_high:
                signal = "BUY SIGNAL ACTIVE"
                entry_price = trigger_high
                sl_price = entry_price - 400
                tg_price = entry_price + 800
            else:
                signal = f"SETUP READY: Buy above ${trigger_high:,.1f}"
        else:
            signal = "WAIT: Looking for Red candle below 15m 51 EMA"

    elif trend == "DOWNTREND":
        if is_prev_green and prev_above_ema:
            trigger_low = prev_15m['low']
            if curr_15m['low'] < trigger_low:
                signal = "SELL SIGNAL ACTIVE"
                entry_price = trigger_low
                sl_price = entry_price + 400
                tg_price = entry_price - 800
            else:
                signal = f"SETUP READY: Sell below ${trigger_low:,.1f}"
        else:
            signal = "WAIT: Looking for Green candle above 15m 51 EMA"

    # Display Signal Box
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

    # Last 15m Candle Details
    with st.expander("Last Closed 15M Candle Details"):
        st.write(f"**Open:** {prev_15m['open']} | **High:** {prev_15m['high']} | **Low:** {prev_15m['low']} | **Close:** {prev_15m['close']}")
        st.write(f"**15m 51 EMA:** {prev_15m['ema51']:.2f}")

    if st.button("Refresh Live Data"):
        st.rerun()

except Exception as e:
    st.error(f"Error fetching data: {e}")
  
