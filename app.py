import io, zipfile
from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 21 EMA Partial TP", layout="wide")
st.title("ETH 21 EMA — 50% @ 1:2 (+40) & 50% @ 1:3 (+60)")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS = 20.0
TP1_PTS = 40.0
TP2_PTS = 60.0
MAX_SL, MAX_TP, MAX_TR = 60.0, 120.0, 3

years = st.selectbox("Years", [1, 2, 3, 5], index=0)
lookback = st.slider("Lookback", 1, 4, 3)
ema_tol = st.slider("Max Dist from 21 EMA (pts)", 5, 25, 20, step=5)
run_btn = st.button("Run Partial TP Backtest", type="primary")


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
    return sample_eth_df(n_yrs)
  df = pd.concat(dfs, ignore_index=True)
  df["ts"] = pd.to_numeric(df["t"], errors="coerce").fillna(0).astype("int64")
  df["ts"] = df["ts"].apply(lambda x: x // 1_000_000 if x > 1e14 else x // 1_000)
  df = df[df["ts"] > 0].drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
  for k in ["o", "h", "l", "c"]:
    df[k] = pd.to_numeric(df[k], errors="coerce")
  df = df.dropna(subset=["o", "h", "l", "c"]).reset_index(drop=True)
  df["dt"] = pd.to_datetime(df["ts"], unit="s")
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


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


def stats_row(d_all, s_name):
  sub = d_all[d_all["Side"] == s_name]
  n = len(sub)
  full_tp = int((sub["Out"] == "FULL_TP").sum())
  part_tp = int((sub["Out"] == "HALF_TP_BE").sum())
  sl_n = int((sub["Out"] == "SL").sum())
  win_like = full_tp + part_tp
  wr = round(win_like / n * 100, 1) if n else 0.0
  pts = round(float(sub["Pts"].sum()), 1) if n else 0.0
  return {"Side": s_name, "Trades": n, "FULL_TP(+50)": full_tp, "HALF+BE(+20)": part_tp, "SL(-20)": sl_n, "Hit 1:2+ %": wr, "Net Points": pts}


def run_sim(df, lb, tol):
  h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
  h1["up"] = (h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  days, h1k = df["dt"].dt.strftime("%Y-%m-%d").tolist(), df["dt"].dt.floor("h").tolist()
  trades = []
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
          trades.append({"Date": e_day, "Side": side, "Out": "SL", "Pts": -SL_PTS})
          if e_day == cur_d:
            d_sl += SL_PTS
          in_p = False
        elif hit_tp2:
          pts_val = 0.5 * TP1_PTS + 0.5 * TP2_PTS
          trades.append({"Date": e_day, "Side": side, "Out": "FULL_TP", "Pts": pts_val})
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
          trades.append({"Date": e_day, "Side": side, "Out": "FULL_TP", "Pts": pts_val})
          if e_day == cur_d:
            d_tp += pts_val
          in_p = False
        elif hit_be:
          pts_val = 0.5 * TP1_PTS
          trades.append({"Date": e_day, "Side": side, "Out": "HALF_TP_BE", "Pts": pts_val})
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
  return pd.DataFrame(trades)


if run_btn:
  df = load_eth(int(years))
  res = run_sim(df, int(lookback), int(ema_tol))
  if res.empty:
    st.warning("0 trades malya.")
    st.stop()
  tot_win = int((res["Out"] != "SL").sum())
  c1, c2, c3 = st.columns(3)
  c1.metric("Total Trades", len(res))
  c2.metric("1:2+ Hit Rate %", round(tot_win / len(res) * 100, 1))
  c3.metric("Net Points", round(float(res["Pts"].sum()), 1))
  st.subheader("BUY vs SELL (50% @ 1:2 + BE + 50% @ 1:3)")
  st.dataframe(pd.DataFrame([stats_row(res, "BUY"), stats_row(res, "SELL")]), hide_index=True, use_container_width=True)