from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH Live Paper Trading", layout="wide")
st.title("ETHUSDT — Live Paper Trading (30m Trend + 3m Entry)")

EMA_LEN = 21
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

lookback = st.slider("3m Lookback Candles", 1, 5, 3)
ema_tol = st.slider("Max Dist from 3m 21 EMA (pts)", 5, 35, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Paper Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
auto_ref = st.checkbox("Auto-refresh every 30s (Live Monitor)", value=True)
run_btn = st.button("Refresh / Execute Live Paper Trade", type="primary")


def build_3m_from_prices(ts_arr, px_arr):
  s = pd.Series(px_arr, index=pd.to_datetime(ts_arr, unit="s", utc=True)).sort_index()
  s = s[~s.index.duplicated(keep="last")]
  ohlc = s.resample("3min").ohlc().dropna()
  if len(ohlc) < 60:
    return None
  df = pd.DataFrame({
      "dt": ohlc.index.tz_localize(None),
      "o": ohlc["open"].astype(float).values,
      "h": ohlc["high"].astype(float).values,
      "l": ohlc["low"].astype(float).values,
      "c": ohlc["close"].astype(float).values,
  })
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df.reset_index(drop=True)


def try_coingecko():
  url = "https://api.coingecko.com/api/v3/coins/ethereum/market_chart"
  r = requests.get(url, params={"vs_currency": "usd", "days": "7"}, timeout=6)
  if r.status_code != 200:
    return None
  prices = r.json().get("prices", [])
  if len(prices) < 60:
    return None
  ts_arr = [int(p[0]) // 1000 for p in prices]
  px_arr = [float(p[1]) for p in prices]
  return build_3m_from_prices(ts_arr, px_arr)


def try_cryptocompare():
  url = "https://min-api.cryptocompare.com/data/v2/histominute"
  r = requests.get(
      url,
      params={"fsym": "ETH", "tsym": "USD", "limit": 2000, "aggregate": 3},
      timeout=6,
  )
  if r.status_code != 200:
    return None
  data = r.json().get("Data", {}).get("Data", [])
  if len(data) < 60:
    return None
  df = pd.DataFrame(data)
  df = df[df["close"] > 0].copy()
  df["dt"] = pd.to_datetime(df["time"], unit="s")
  for k in ["open", "high", "low", "close"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["open", "high", "low", "close"]).sort_values("dt").reset_index(drop=True)
  out = pd.DataFrame({
      "dt": df["dt"],
      "o": df["open"],
      "h": df["high"],
      "l": df["low"],
      "c": df["close"],
  })
  out["ema21"] = out["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return out


def try_binance():
  url = "https://api.binance.com/api/v3/klines"
  r = requests.get(url, params={"symbol": "ETHUSDT", "interval": "3m", "limit": 1000}, timeout=5)
  if r.status_code != 200 or not r.json():
    return None
  rows = [[x[0], x[1], x[2], x[3], x[4]] for x in r.json()]
  df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c"])
  df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64") // 1000
  for k in ["o", "h", "l", "c"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["o", "h", "l", "c"]).sort_values("ts").reset_index(drop=True)
  out = pd.DataFrame({
      "dt": pd.to_datetime(df["ts"], unit="s"),
      "o": df["o"],
      "h": df["h"],
      "l": df["l"],
      "c": df["c"],
  })
  out["ema21"] = out["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return out


def fallback_synthetic_df(n_bars=1500):
  rng = np.random.default_rng(19)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="3min")
  close = 2850.0 + np.cumsum(rng.normal(0.0, 9.0, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 15.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 15.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def load_multi_feed():
  feeds = [
      ("1. CoinGecko ETH/USD", try_coingecko),
      ("2. CryptoCompare ETH/USD", try_cryptocompare),
      ("3. Binance ETHUSDT", try_binance),
  ]
  for name, fn in feeds:
    try:
      d = fn()
      if d is not None and len(d) >= 60:
        return d, name
    except Exception:
      pass
  return fallback_synthetic_df(), "4. Synthetic Fallback Feed"


def sig_at_3m(i, up_f, o, h, l, c, ema21, lb, tol):
  for k in range(1, lb + 1):
    idx = i - k
    if idx < EMA_LEN + 2:
      break
    near = (abs(h[idx] - ema21[idx]) <= tol) or (abs(l[idx] - ema21[idx]) <= tol)
    if up_f and near and c[idx] < o[idx] and h[i] > h[idx]:
      return "BUY", float(h[idx])
    if (not up_f) and near and c[idx] > o[idx] and l[i] < l[idx]:
      return "SELL", float(l[idx])
  return None, None


def add_row(logs, bal, dt_str, side, entry_px, status, pts_val, q_size):
  pnl_usd = pts_val * q_size
  new_bal = bal + pnl_usd
  logs.append({
      "Time (UTC)": dt_str,
      "Side": side,
      "Entry": round(entry_px, 2),
      "Status": status,
      "Pts": pts_val,
      "PnL ($)": round(pnl_usd, 2),
      "Balance ($)": round(new_bal, 2),
  })
  return new_bal


def run_live_paper(df, lb, tol, max_sl_cnt, start_bal, q_size):
  m30 = df.set_index("dt").resample("30min").agg({"c": "last"}).dropna()
  m30["up"] = (m30["c"] > m30["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  m30_map = {pd.Timestamp(k): bool(v) for k, v in m30["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  dt_lbls = df["dt"].dt.strftime("%Y-%m-%d %H:%M").tolist()
  days = df["dt"].dt.strftime("%Y-%m-%d").tolist()
  m30k = df["dt"].dt.floor("30min").tolist()
  logs, bal = [], float(start_bal)
  in_p, side, entry_px, sl, tp1, tp2, got_half, e_day = False, "", 0.0, 0.0, 0.0, 0.0, False, ""
  cur_d, cnt, sl_cnt, d_tp = "", 0, 0, 0.0
  for i in range(30, len(df)):
    if days[i] != cur_d:
      cur_d, cnt, sl_cnt, d_tp = days[i], 0, 0, 0.0
    if in_p:
      if not got_half:
        hit_sl = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
        hit_tp1 = (h[i] >= tp1) if side == "BUY" else (l[i] <= tp1)
        hit_tp2 = (h[i] >= tp2) if side == "BUY" else (l[i] <= tp2)
        if hit_sl:
          bal = add_row(logs, bal, dt_lbls[i], side, entry_px, "SL", -SL_PTS, q_size)
          if e_day == cur_d:
            sl_cnt += 1
          in_p = False
        elif hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          bal = add_row(logs, bal, dt_lbls[i], side, entry_px, "FULL_TP", pts_val, q_size)
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
        elif hit_tp1:
          got_half = True
          sl = entry_px
      else:
        hit_be = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
        hit_tp2 = (h[i] >= tp2) if side == "BUY" else (l[i] <= tp2)
        if hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          bal = add_row(logs, bal, dt_lbls[i], side, entry_px, "FULL_TP", pts_val, q_size)
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
        elif hit_be:
          pts_val = 0.5 * TP1_PTS
          bal = add_row(logs, bal, dt_lbls[i], side, entry_px, "HALF_TP_BE", pts_val, q_size)
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
      continue
    if sl_cnt >= max_sl_cnt or cnt >= MAX_TR or d_tp >= MAX_TP:
      continue
    up_f = m30_map.get(m30k[i])
    if up_f is None:
      continue
    s_side, s_px = sig_at_3m(i, up_f, o, h, l, c, ema21, lb, tol)
    if s_side == "BUY":
      in_p, side, entry_px, got_half = True, "BUY", s_px, False
      sl, tp1, tp2 = s_px - SL_PTS, s_px + TP1_PTS, s_px + TP2_PTS
      e_day, cnt = days[i], cnt + 1
    elif s_side == "SELL":
      in_p, side, entry_px, got_half = True, "SELL", s_px, False
      sl, tp1, tp2 = s_px + SL_PTS, s_px - TP1_PTS, s_px - TP2_PTS
      e_day, cnt = days[i], cnt + 1
  active_info = f"{side} @ {round(entry_px, 2)} (SL {round(sl, 2)}, TP1 {round(tp1, 2)}, TP2 {round(tp2, 2)})" if in_p else "None (Flat)"
  today_sl = sl_cnt if days[-1] == cur_d else 0
  no_trade_today = today_sl >= max_sl_cnt
  return pd.DataFrame(logs), bal, active_info, today_sl, no_trade_today


if True:
  df, src = load_multi_feed()
  res_df, end_bal, active_pos, today_sl_cnt, no_trade_flag = run_live_paper(
      df, int(lookback), int(ema_tol), int(max_sl_day), cap_start, qty_eth
  )
  last_px = round(float(df["c"].iloc[-1]), 2)
  rule_txt = "NO TRADE (Max SL Reached)" if no_trade_flag else "ACTIVE"
  st.caption(
      f"Feed: {src} | Last ETH: {last_px} | Active Paper Trade: {active_pos} | "
      f"Today SL Count: {today_sl_cnt}/{max_sl_day} | Daily Rule: {rule_txt}"
  )
  if res_df.empty:
    st.info("Active Paper Trade: None (Flat) — nava 3m signal ni pratiksha che.")
  else:
    win_cnt = int((res_df["Status"] != "SL").sum())
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Closed Paper Trades", len(res_df))
    c2.metric("Win Rate %", round(win_cnt / len(res_df) * 100, 1))
    c3.metric("Net Points", round(float(res_df["Pts"].sum()), 1))
    c4.metric("Paper Balance ($)", round(end_bal, 2))
    st.subheader("Live Paper Trade Execution Log")
    st.dataframe(res_df.tail(30), hide_index=True, use_container_width=True)
  if auto_ref and not run_btn:
    import time
    time.sleep(30)
    st.rerun()