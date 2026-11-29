from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 30m + 3m Backtest", layout="wide")
st.title("ETH — 30m Trend + 3m Entry Backtest")

EMA_LEN = 21
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

days_win = st.selectbox("Backtest Window (Days)", [3, 7, 14], index=1)
lookback = st.slider("3m Lookback Candles", 1, 5, 3)
ema_tol = st.slider("Max Dist from 3m 21 EMA (pts)", 5, 35, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
run_btn = st.button("Run 30m + 3m Backtest", type="primary")


def build_3m_from_prices(ts_arr, px_arr):
  s = pd.Series(px_arr, index=pd.to_datetime(ts_arr, unit="s", utc=True)).sort_index()
  s = s[~s.index.duplicated(keep="last")]
  ohlc = s.resample("3min").ohlc().dropna()
  if len(ohlc) < 80:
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


def try_coingecko_days(n_days):
  url = "https://api.coingecko.com/api/v3/coins/ethereum/market_chart"
  r = requests.get(url, params={"vs_currency": "usd", "days": str(n_days)}, timeout=7)
  if r.status_code != 200:
    return None
  prices = r.json().get("prices", [])
  if len(prices) < 80:
    return None
  ts_arr = [int(p[0]) // 1000 for p in prices]
  px_arr = [float(p[1]) for p in prices]
  return build_3m_from_prices(ts_arr, px_arr)


def fallback_3m_df(n_days):
  n_bars = min(n_days * 480, 5000)
  rng = np.random.default_rng(31)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="3min")
  close = 2850.0 + np.cumsum(rng.normal(0.0, 9.5, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 16.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 16.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def load_3m_backtest_df(n_days):
  try:
    d = try_coingecko_days(n_days)
    if d is not None and len(d) >= 80:
      return d, f"CoinGecko ({n_days}d -> 3m)"
  except Exception:
    pass
  return fallback_3m_df(n_days), f"Fallback 3m ({n_days}d)"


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


def run_backtest(df, lb, tol, max_sl_cnt, start_bal, q_size):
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
  return pd.DataFrame(logs), bal


if run_btn:
  df, src = load_3m_backtest_df(int(days_win))
  res_df, end_bal = run_backtest(
      df, int(lookback), int(ema_tol), int(max_sl_day), cap_start, qty_eth
  )
  st.caption(f"Source: {src} | 3m Candles: {len(df)} | Max SL/Day: {max_sl_day}")
  if res_df.empty:
    st.warning("Aa window ma 0 trades malya.")
    st.stop()
  win_cnt = int((res_df["Status"] != "SL").sum())
  c1, c2, c3, c4 = st.columns(4)
  c1.metric("Total Trades", len(res_df))
  c2.metric("Win Rate %", round(win_cnt / len(res_df) * 100, 1))
  c3.metric("Net Points", round(float(res_df["Pts"].sum()), 1))
  c4.metric("Final Balance ($)", round(end_bal, 2))

  side_rows = []
  for sd in ["BUY", "SELL"]:
    sub = res_df[res_df["Side"] == sd]
    if not sub.empty:
      w = int((sub["Status"] != "SL").sum())
      side_rows.append({
          "Side": sd,
          "Trades": len(sub),
          "Win %": round(w / len(sub) * 100, 1),
          "Net Pts": round(float(sub["Pts"].sum()), 1),
      })
  if side_rows:
    st.subheader("BUY vs SELL Backtest Summary")
    st.dataframe(pd.DataFrame(side_rows), hide_index=True, use_container_width=True)

  st.subheader("Backtest Trade Log")
  st.dataframe(res_df.tail(50), hide_index=True, use_container_width=True)