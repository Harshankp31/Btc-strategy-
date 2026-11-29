from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH Live Paper Trading", layout="wide")
st.title("ETHUSDT — Live Paper Trading (21 EMA)")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

lookback = st.slider("Lookback", 1, 4, 3)
ema_tol = st.slider("Max Dist from 21 EMA (pts)", 5, 30, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Paper Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
auto_ref = st.checkbox("Auto-refresh every 30s (Live Monitor)", value=False)
run_btn = st.button("Refresh / Run Live Paper Trading", type="primary")


def fallback_live_df(n_bars=900):
  rng = np.random.default_rng(7)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="15min")
  close = 2650.0 + np.cumsum(rng.normal(0.0, 12.0, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 16.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 16.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def fetch_live_eth(limit=900):
  url = "https://api.binance.com/api/v3/klines"
  try:
    r = requests.get(url, params={"symbol": PAIR, "interval": "15m", "limit": limit}, timeout=6)
    if r.status_code == 200 and r.json():
      rows = [[x[0], x[1], x[2], x[3], x[4]] for x in r.json()]
      df = pd.DataFrame(rows, columns=["t", "o", "h", "l", "c"])
      df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64") // 1000
      for k in ["o", "h", "l", "c"]:
        df[k] = pd.to_numeric(df[k], errors="coerce")
      df = df.dropna(subset=["o", "h", "l", "c"]).sort_values("ts").reset_index(drop=True)
      df["dt"] = pd.to_datetime(df["ts"], unit="s")
      df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
      return df, "Binance Live 15m API"
  except Exception:
    pass
  return fallback_live_df(), "Fallback Feed (API unavailable)"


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
  df, src = fetch_live_eth()
  res_df, end_bal, active_pos, today_sl_cnt = run_live_paper(
      df, int(lookback), int(ema_tol), int(max_sl_day), cap_start, qty_eth
  )
  last_px = round(float(df["c"].iloc[-1]), 2)
  st.caption(f"Feed: {src} | Last ETH Price: {last_px} | Active Paper Trade: {active_pos} | Today SL Count: {today_sl_cnt}/{max_sl_day}")
  if res_df.empty:
    st.info("Live window ma haju koi paper trade close thayu nathi.")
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