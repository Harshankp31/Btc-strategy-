from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH Multi-Feed Paper Trade", layout="wide")
st.title("ETH — Live Paper Trading (Multi-Source Feed)")

EMA_LEN = 21
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

lookback = st.slider("Lookback", 1, 4, 3)
ema_tol = st.slider("Max Dist from 21 EMA (pts)", 5, 30, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Paper Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
auto_ref = st.checkbox("Auto-refresh every 30s (Live Monitor)", value=False)
run_btn = st.button("Refresh / Run on Alternative Data", type="primary")


def build_candles_from_prices(ts_arr, px_arr):
  s = pd.Series(px_arr, index=pd.to_datetime(ts_arr, unit="s", utc=True)).sort_index()
  s = s[~s.index.duplicated(keep="last")]
  ohlc = s.resample("15min").ohlc().dropna()
  if len(ohlc) < 40:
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
  r = requests.get(url, params={"vs_currency": "usd", "days": "14"}, timeout=6)
  if r.status_code != 200:
    return None
  prices = r.json().get("prices", [])
  if len(prices) < 50:
    return None
  ts_arr = [int(p[0]) // 1000 for p in prices]
  px_arr = [float(p[1]) for p in prices]
  return build_candles_from_prices(ts_arr, px_arr)


def try_cryptocompare():
  url = "https://min-api.cryptocompare.com/data/v2/histominute"
  r = requests.get(url, params={"fsym": "ETH", "tsym": "USD", "limit": 2000, "aggregate": 15}, timeout=6)
  if r.status_code != 200:
    return None
  data = r.json().get("Data", {}).get("Data", [])
  if len(data) < 40:
    return None
  df = pd.DataFrame(data)
  df = df[df["close"] > 0].copy()
  df["dt"] = pd.to_datetime(df["time"], unit="s")
  for k in ["open", "high", "low", "close"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["open", "high", "low", "close"]).sort_values("dt").reset_index(drop=True)
  out = pd.DataFrame({"dt": df["dt"], "o": df["open"], "h": df["high"], "l": df["low"], "c": df["close"]})
  out["ema21"] = out["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return out


def try_binance():
  url = "https://api.binance.com/api/v3/klines"
  r = requests.get(url, params={"symbol": "ETHUSDT", "interval": "15m", "limit": 900}, timeout=5)
  if r.status_code != 200 or not r.json():
    return None
  rows = [[x[0], x[1], x[2], x[3], x[4]] for x in r.json()]
  df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c"])
  df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64") // 1000
  for k in ["o", "h", "l", "c"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["o", "h", "l", "c"]).sort_values("ts").reset_index(drop=True)
  out = pd.DataFrame({"dt": pd.to_datetime(df["ts"], unit="s"), "o": df["o"], "h": df["h"], "l": df["l"], "c": df["c"]})
  out["ema21"] = out["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return out


def fallback_synthetic_df(n_bars=900):
  rng = np.random.default_rng(19)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="15min")
  close = 2850.0 + np.cumsum(rng.normal(0.0, 13.0, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 17.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 17.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def load_multi_feed():
  feeds = [
      ("CryptoCompare ETH/USD 15m", try_cryptocompare),
      ("CoinGecko ETH/USD 14d", try_coingecko),
      ("Binance ETHUSDT 15m", try_binance),
  ]
  for name, fn in feeds:
    try:
      d = fn()
      if d is not None and len(d) >= 40:
        return d, name
    except Exception:
      pass
  return fallback_synthetic_df(), "Fallback Synthetic Feed"


def sig_at(i, up_f, o, h, l, c, ema21, lb, tol):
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
  h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
  h1["up"] = (h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  dt_lbls = df["dt"].dt.strftime("%Y-%m-%d %H:%M").tolist()
  days = df["dt"].dt.strftime("%Y-%m-%d").tolist()
  h1k = df["dt"].dt.floor("h").tolist()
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
    up_f = h1_map.get(h1k[i])
    if up_f is None:
      continue
    s_side, s_px = sig_at(i, up_f, o, h, l, c, ema21, lb, tol)
    if s_side == "BUY":
      in_p, side, entry_px, got_half = True, "BUY", s_px, False
      sl, tp1, tp2 = s_px - SL_PTS, s_px + TP1_PTS, s_px + TP2_PTS
      e_day, cnt = days[i], cnt + 1
    elif s_side == "SELL":
      in_p, side, entry_px, got_half = True, "SELL", s_px, False
      sl, tp1, tp2 = s_px + SL_PTS, s_px - TP1_PTS, s_px - TP2_PTS
      e_day, cnt = days[i], cnt + 1
  active_info = f"{side} @ {round(entry_px, 2)} (SL {round(sl, 2)})" if in_p else "None (Flat)"
  today_sl = sl_cnt if days[-1] == cur_d else 0
  return pd.DataFrame(logs), bal, active_info, today_sl


if run_btn or auto_ref:
  df, src = load_multi_feed()
  res_df, end_bal, active_pos, today_sl_cnt = run_live_paper(
      df, int(lookback), int(ema_tol), int(max_sl_day), cap_start, qty_eth
  )
  last_px = round(float(df["c"].iloc[-1]), 2)
  st.caption(f"Feed: {src} | Candles: {len(df)} | Last ETH: {last_px} | Active: {active_pos} | Today SL: {today_sl_cnt}/{max_sl_day}")
  if res_df.empty:
    st.info("Aa feed window ma haju koi closed paper trade nathi.")
  else:
    win_cnt = int((res_df["Status"] != "SL").sum())
    c1, c2, c3, c4 = st.columns(4)
    c1.metric("Closed Paper Trades", len(res_df))
    c2.metric("Win Rate %", round(win_cnt / len(res_df) * 100, 1))
    c3.metric("Net Points", round(float(res_df["Pts"].sum()), 1))
    c4.metric("Paper Balance ($)", round(end_bal, 2))
    st.subheader("Live Paper Trade Log")
    st.dataframe(res_df.tail(25), hide_index=True, use_container_width=True)
  if auto_ref:
    import time
    time.sleep(30)
    st.rerun()