import io, zipfile
from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 21 EMA Paper Trade", layout="wide")
st.title("ETH 21 EMA — Paper Trading Dashboard")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_SL, MAX_TP, MAX_TR = 60.0, 120.0, 3

years = st.selectbox("Years", [1, 2, 3, 5], index=0)
lookback = st.slider("Lookback", 1, 4, 3)
ema_tol = st.slider("Max Dist from 21 EMA (pts)", 5, 30, 25, step=5)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Paper Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
run_btn = st.button("Run Paper Trading Simulation", type="primary")


def months_list(n_yrs):
  now = datetime.now(timezone.utc)
  y, m, out = now.year, now.month, []
  for _ in range(n_yrs * 12):
    m -= 1
    if m == 0:
      m, y = 12, y - 1
    out.append(f"{y}-{m:02d}")
  return sorted(out)


def sample_eth_df(n_yrs):
  n_bars = min(n_yrs * 96 * 90, 8000)
  rng = np.random.default_rng(42)
  idx = pd.date_range(end=datetime.now(timezone.utc), periods=n_bars, freq="15min")
  close = 2600.0 + np.cumsum(rng.normal(0.0, 14.0, size=n_bars))
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  high = np.maximum(open_p, close) + rng.uniform(2.0, 18.0, size=n_bars)
  low = np.minimum(open_p, close) - rng.uniform(2.0, 18.0, size=n_bars)
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


@st.cache_data(show_spinner=False)
def load_eth(n_yrs):
  dfs, cols = [], ["t", "o", "h", "l", "c"]
  for ym in months_list(n_yrs):
    url = "https://data.binance.vision/data/spot/monthly/klines/" + PAIR + "/15m/" + PAIR + "-15m-" + ym + ".zip"
    try:
      r = requests.get(url, timeout=4)
      if r.status_code == 200:
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        with zf.open(zf.namelist()[0]) as f:
          dfs.append(pd.read_csv(f, header=None, usecols=[0, 1, 2, 3, 4], names=cols))
    except Exception:
      pass
  if not dfs:
    return sample_eth_df(n_yrs), "Offline/Fallback Data"
  df = pd.concat(dfs, ignore_index=True)
  df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64")
  df["ts"] = df["ts"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
  df = df[df["ts"] > 0].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
  for k in ["o", "h", "l", "c"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["o", "h", "l", "c"]).reset_index(drop=True)
  df["dt"] = pd.to_datetime(df["ts"], unit="s")
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df, "Binance Archive Data"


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


def run_paper_sim(df, lb, tol, start_bal, q_size):
  h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
  h1["up"] = (h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  days, h1k = df["dt"].dt.strftime("%Y-%m-%d").tolist(), df["dt"].dt.floor("h").tolist()
  logs = []
  bal = float(start_bal)
  in_p, side, entry_px, sl, tp1, tp2, got_half, e_day = False, "", 0.0, 0.0, 0.0, 0.0, False, ""
  cur_d, cnt, d_sl, d_tp = "", 0, 0.0, 0.0
  for i in range(30, len(df)):
    if days[i] != cur_d:
      cur_d, cnt, d_sl, d_tp = days[i], 0, 0.0, 0.0
    if in_p:
      if not got_half:
        hit_sl = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
        hit_tp1 = (h[i] >= tp1) if side == "BUY" else (l[i] <= tp1)
        hit_tp2 = (h[i] >= tp2) if side == "BUY" else (l[i] <= tp2)
        if hit_sl:
          pts_val = -SL_PTS
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"Date": e_day, "Side": side, "Entry": round(entry_px, 2), "Status": "SL", "Pts": pts_val, "PnL ($)": round(pnl_usd, 2), "Balance ($)": round(bal, 2)})
          if e_day == cur_d:
            d_sl += SL_PTS
          in_p = False
        elif hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"Date": e_day, "Side": side, "Entry": round(entry_px, 2), "Status": "FULL_TP", "Pts": pts_val, "PnL ($)": round(pnl_usd, 2), "Balance ($)": round(bal, 2)})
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
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"Date": e_day, "Side": side, "Entry": round(entry_px, 2), "Status": "FULL_TP", "Pts": pts_val, "PnL ($)": round(pnl_usd, 2), "Balance ($)": round(bal, 2)})
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
        elif hit_be:
          pts_val = 0.5 * TP1_PTS
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"Date": e_day, "Side": side, "Entry": round(entry_px, 2), "Status": "HALF_TP_BE", "Pts": pts_val, "PnL ($)": round(pnl_usd, 2), "Balance ($)": round(bal, 2)})
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
      continue
    if cnt >= MAX_TR or d_sl >= MAX_SL or d_tp >= MAX_TP:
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
  return pd.DataFrame(logs), bal


if run_btn:
  df, src = load_eth(int(years))
  st.caption(f"Source: {src} | Candles: {len(df)}")
  res_df, end_bal = run_paper_sim(df, int(lookback), int(ema_tol), cap_start, qty_eth)
  if res_df.empty:
    st.warning("0 paper trades malya.")
    st.stop()
  win_cnt = int((res_df["Status"] != "SL").sum())
  c1, c2, c3, c4 = st.columns(4)
  c1.metric("Paper Trades", len(res_df))
  c2.metric("Win Rate %", round(win_cnt / len(res_df) * 100, 1))
  c3.metric("Net Points", round(float(res_df["Pts"].sum()), 1))
  c4.metric("Final Balance ($)", round(end_bal, 2))
  st.subheader("Recent Paper Trade Log")
  st.dataframe(res_df.tail(30), hide_index=True, use_container_width=True)