import io, zipfile
from datetime import datetime, timezone
import numpy as np, pandas as pd, requests, streamlit as st

st.set_page_config(page_title="ETH 21 EMA", layout="wide")
st.title("ETH 21 EMA — SL 20 / TP 60")

EMA_LEN, PAIR = 21, "ETHUSDT"
SL_PTS, TG_PTS = 20.0, 60.0
MAX_SL, MAX_TP, MAX_TR = 60.0, 120.0, 3

years = st.selectbox("Years", [1, 2, 3, 5], index=0)
lookback = st.slider("Lookback", 1, 4, 3)
run_btn = st.button("Run ETH 21 EMA Backtest", type="primary")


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
  steps = rng.normal(0.0, 14.0, size=n_bars)
  close = 2600.0 + np.cumsum(steps)
  open_p = np.roll(close, 1)
  open_p[0] = close[0]
  wick_u = rng.uniform(2.0, 18.0, size=n_bars)
  wick_d = rng.uniform(2.0, 18.0, size=n_bars)
  high = np.maximum(open_p, close) + wick_u
  low = np.minimum(open_p, close) - wick_d
  df = pd.DataFrame({"dt": idx, "o": open_p, "h": high, "l": low, "c": close})
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


@st.cache_data(show_spinner=False)
def load_eth(n_yrs):
  dfs = []
  cols = ["t", "o", "h", "l", "c"]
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
    return sample_eth_df(n_yrs), "Offline/Fallback Data (Binance blocked on cloud)"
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


def sig_at(i, up_f, o, h, l, c, ema21, lb):
  for k in range(1, lb + 1):
    idx = i - k
    if idx < EMA_LEN + 2:
      break
    near = (abs(h[idx] - ema21[idx]) <= SL_PTS) or (abs(l[idx] - ema21[idx]) <= SL_PTS)
    if up_f and near and c[idx] < o[idx] and h[i] > h[idx]:
      return "BUY", float(h[idx])
    if (not up_f) and near and c[idx] > o[idx] and l[i] < l[idx]:
      return "SELL", float(l[idx])
  return None, None


def stats_row(d_all, s_name):
  sub = d_all[d_all["Side"] == s_name]
  n = len(sub)
  tp_n = int((sub["Out"] == "TP").sum())
  sl_n = int((sub["Out"] == "SL").sum())
  wr = round(tp_n / n * 100, 1) if n else 0.0
  pts = round(float(sub["Pts"].sum()), 1) if n else 0.0
  return {"Side": s_name, "Trades": n, "TP": tp_n, "SL": sl_n, "Win Rate %": wr, "Net Points": pts}


def run_sim(df, lb):
  h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
  h1["up"] = (h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()).shift(1)
  h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}
  o, h, l, c, ema21 = df["o"].tolist(), df["h"].tolist(), df["l"].tolist(), df["c"].tolist(), df["ema21"].tolist()
  days, h1k = df["dt"].dt.strftime("%Y-%m-%d").tolist(), df["dt"].dt.floor("h").tolist()
  trades, in_p, side, sl, tg, e_day = [], False, "", 0.0, 0.0, ""
  cur_d, cnt, d_sl, d_tp = "", 0, 0.0, 0.0
  for i in range(30, len(df)):
    if days[i] != cur_d:
      cur_d, cnt, d_sl, d_tp = days[i], 0, 0.0, 0.0
    if in_p:
      hit_sl = (l[i] <= sl) if side == "BUY" else (h[i] >= sl)
      hit_tp = (h[i] >= tg) if side == "BUY" else (l[i] <= tg)
      if hit_sl:
        trades.append({"Date": e_day, "Side": side, "Out": "SL", "Pts": -SL_PTS})
        if e_day == cur_d:
          d_sl += SL_PTS
        in_p = False
      elif hit_tp:
        trades.append({"Date": e_day, "Side": side, "Out": "TP", "Pts": TG_PTS})
        if e_day == cur_d:
          d_tp += TG_PTS
        in_p = False
      continue
    if cnt >= MAX_TR or d_sl >= MAX_SL or d_tp >= MAX_TP:
      continue
    up_f = h1_map.get(h1k[i])
    if up_f is None:
      continue
    s_side, s_px = sig_at(i, up_f, o, h, l, c, ema21, lb)
    if s_side == "BUY":
      in_p, side = True, "BUY"
      sl, tg = s_px - SL_PTS, s_px + TG_PTS
      e_day, cnt = days[i], cnt + 1
    elif s_side == "SELL":
      in_p, side = True, "SELL"
      sl, tg = s_px + SL_PTS, s_px - TG_PTS
      e_day, cnt = days[i], cnt + 1
  return pd.DataFrame(trades)


if run_btn:
  df, src = load_eth(int(years))
  st.caption(f"Source: {src} | Candles: {len(df)}")
  res = run_sim(df, int(lookback))
  if res.empty:
    st.warning("0 trades malya.")
    st.stop()
  tot_tp = int((res["Out"] == "TP").sum())
  c1, c2, c3 = st.columns(3)
  c1.metric("Total Trades", len(res))
  c2.metric("Win Rate %", round(tot_tp / len(res) * 100, 1))
  c3.metric("Net Points", round(float(res["Pts"].sum()), 1))
  st.subheader("BUY vs SELL")
  st.dataframe(pd.DataFrame([stats_row(res, "BUY"), stats_row(res, "SELL")]), hide_index=True, use_container_width=True)
  col1, col2 = st.columns(2)
  with col1:
    st.subheader("Top 10 BUY Days")
    b_df = res[res["Side"] == "BUY"].groupby("Date", as_index=False)["Pts"].sum().sort_values("Pts", ascending=False).head(10)
    st.dataframe(b_df, hide_index=True, use_container_width=True)
  with col2:
    st.subheader("Top 10 SELL Days")
    s_df = res[res["Side"] == "SELL"].groupby("Date", as_index=False)["Pts"].sum().sort_values("Pts", ascending=False).head(10)
    st.dataframe(s_df, hide_index=True, use_container_width=True)