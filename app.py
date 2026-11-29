import io, zipfile
from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 21 EMA Max 3 SL/Day", layout="wide")
st.title("ETH 21 EMA — Max 3 SL/Day (No Trade After 3 SL)")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS, TP1_PTS, TP2_PTS = 20.0, 40.0, 60.0
MAX_TP, MAX_TR = 120.0, 6

years = st.selectbox("Years", [1, 2, 3, 5], index=0)
lookback = st.slider("Lookback", 1, 4, 3)
ema_tol = st.slider("Max Dist from 21 EMA (pts)", 5, 30, 25, step=5)
max_sl_day = st.slider("Max Full SL Trades Per Day", 1, 5, 3, step=1)
cap_start = st.number_input("Virtual Capital (USD)", min_value=100.0, value=10000.0, step=500.0)
qty_eth = st.number_input("Paper Position Size (ETH)", min_value=0.01, value=0.5, step=0.1)
run_btn = st.button("Run Backtest (Max 3 SL/Day)", type="primary")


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


def run_sim(df, lb, tol, max_sl_cnt, start_bal, q_size):
  h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
  h1["up"] = (h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  days, h1k = df["dt"].dt.strftime("%Y-%m-%d").tolist(), df["dt"].dt.floor("h").tolist()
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
          pts_val = -SL_PTS
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"Date": e_day, "Side": side, "Entry": round(entry_px, 2), "Status": "SL", "Pts": pts_val, "PnL ($)": round(pnl_usd, 2), "Balance ($)": round(bal, 2)})
          if e_day == cur_d:
            sl_cnt += 1
          in_p = False
        elif hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          pnl_usd = pts_val * q_size
          bal += pnl_usd
          logs.append({"}