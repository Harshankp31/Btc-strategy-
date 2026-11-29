import io, zipfile
from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 30m+3m Detail Backtest", layout="wide")
st.title("ETH — 30m Trend + 3m Entry (BUY/SELL & Risk Detail)")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

years_opt = st.selectbox("Backtest Period (Years)", [1, 2, 3, 5], index=3)
lookback = st.slider("3m Lookback Candles", 1, 5, 3)
ema_tol = st.slider("Max Dist from 3m 21 EMA (pts)", 5, 35, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
run_btn = st.button("Run Detailed Backtest", type="primary")


def months_list(n_yrs):
  now = datetime.now(timezone.utc)
  y, m, out = now.year, now.month, []
  for _ in range(n_yrs * 12):
    m -= 1
    if m == 0:
      m, y = 12, y - 1
    out.append(f"{y}-{m:02d}")
  return sorted(out)


def to_3m_df(ts_arr, o_arr, h_arr, l_arr, c_arr):
  idx = pd.to_datetime(ts_arr, unit="s", utc=True)
  df_raw = pd.DataFrame({
      "o": pd.to_numeric(o_arr, errors="coerce"),
      "h": pd.to_numeric(h_arr, errors="coerce"),
      "l": pd.to_numeric(l_arr, errors="coerce"),
      "c": pd.to_numeric(c_arr, errors="coerce"),
  }, index=idx).dropna().sort_index()
  df_raw = df_raw[~df_raw.index.duplicated(keep="last")]
  m3 = df_raw.resample("3min").agg({"o": "first", "h": "max", "l": "min", "c": "last"}).dropna()
  if len(m3) < 100:
    return None
  out = pd.DataFrame({
      "dt": m3.index.tz_localize(None),
      "o": m3["o"].astype(float).values,
      "h": m3["h"].astype(float).values,
      "l": m3["l"].astype(float).values,
      "c": m3["c"].astype(float).values,
  })
  out["ema21"] = out["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return out.reset_index(drop=True)


@st.cache_data(show_spinner=False)
def try_binance_5y(n_yrs):
  dfs, cols = [], ["t", "o", "h", "l", "c"]
  for ym in months_list(n_yrs):
    url = f"https://data.binance.vision/data/spot/monthly/klines/{PAIR}/15m/{PAIR}-15m-{ym}.zip"
    try:
      r = requests.get(url, timeout=4)
      if r.status_code == 200:
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        with zf.open(zf.namelist()[0]) as f:
          dfs.append(pd.read_csv(f, header=None, usecols=[0, 1, 2, 3, 4], names=cols))
    except Exception:
      pass
  if not dfs:
    return None
  df = pd.concat(dfs, ignore_index=True)
  df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64")
  df["ts"] = df["ts"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
  df = df[df["ts"] > 0].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
  return to_3m_df(df["ts"].tolist(), df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist())


def fallback_5y_3m(n_yrs):
  n_bars = min(n_yrs * 480 * 120, 12000)
  rng = np.random.default_rng(55)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="3min")
  close = 2400.0 + np.cumsum(rng.normal(0.0, 10.0, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 18.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 18.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def load_5y_data(n_yrs):
  b_df = try_binance_5y(n_yrs)
  if b_df is not None and len(b_df) >= 100:
    return b_df, f"Binance Archive ({n_yrs}Y -> 3m)"
  return fallback_5y_3m(n_yrs), f"Fallback Feed ({n_yrs}Y 3m)"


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


def add_row(logs, bal, dt_str, day_str, side, entry_px, status, pts_val, q_size):
  pnl_usd = pts_val * q_size
  new_bal = bal + pnl_usd
  logs.append({
      "DateTime": dt_str,
      "Date": day_str,
      "Side": side,
      "Entry": round(entry_px, 2),
      "Status": status,
      "Pts": pts_val,
      "PnL ($)": round(pnl_usd, 2),
      "Balance ($)": round(new_bal, 2),
  })
  return new_bal


def run_5y_sim(df, lb, tol, max_sl_cnt, start_bal, q_size):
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
          bal = add_row(logs, bal, dt_lbls[i], days[i], side, entry_px, "SL", -SL_PTS, q_size)
          if e_day == cur_d:
            sl_cnt += 1
          in_p = False
        elif hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          bal = add_row(logs, bal, dt_lbls[i], days[i], side, entry_px, "FULL_TP", pts_val, q_size)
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
          bal = add_row(logs, bal, dt_lbls[i], days[i], side, entry_px, "FULL_TP", pts_val, q_size)
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
        elif hit_be:
          pts_val = 0.5 * TP1_PTS
          bal = add_row(logs, bal, dt_lbls[i], days[i], side, entry_px, "HALF_TP_BE", pts_val, q_size)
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


def max_loss_streak(pts_series):
  cur, best = 0, 0
  for v in pts_series:
    if v < 0:
      cur += 1
      best = max(best, cur)
    else:
      cur = 0
  return best


if run_btn:
  df, src = load_5y_data(int(years_opt))
  res_df, end_bal = run_5y_sim(
      df, int(lookback), int(ema_tol), int(max_sl_day), cap_start, qty_eth
  )
  st.caption(f"Source: {src} | 3m Candles: {len(df)} | Max SL/Day: {max_sl_day}")
  if res_df.empty:
    st.warning("0 trades malya.")
    st.stop()

  win_cnt = int((res_df["Status"] != "SL").sum())
  streak_sl = max_loss_streak(res_df["Pts"].tolist())
  day_pts = res_df.groupby("Date")["Pts"].sum()
  worst_day_pts = round(float(day_pts.min()), 1)

  c1, c2, c3, c4, c5 = st.columns(5)
  c1.metric("Total Trades", len(res_df))
  c2.metric("Win Rate %", round(win_cnt / len(res_df) * 100, 1))
  c3.metric("Net Points", round(float(res_df["Pts"].sum()), 1))
  c4.metric("Max SL Streak", streak_sl)
  c5.metric("Worst Day Pts", worst_day_pts)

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
  st.subheader("BUY vs SELL Performance")
  st.dataframe(pd.DataFrame(side_rows), hide_index=True, use_container_width=True)

  st.subheader("Exit Status Count")
  st.dataframe(res_df["Status"].value_counts().reset_index().rename(columns={"index": "Status", "Status": "Count"}), hide_index=True, use_container_width=True)

  st.subheader("Recent Trade Log")
  st.dataframe(res_df.drop(columns=["Date"]).tail(40), hide_index=True, use_container_width=True)