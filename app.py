import io
import zipfile
from datetime import datetime, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="51 EMA BUY vs SELL", layout="wide")
st.title("51 EMA Strategy — BUY vs SELL")

pair = st.selectbox("Pair", ["ETHUSDT", "BTCUSDT"])
years = st.selectbox("Years", [1, 2, 3, 5], index=3)
lookback = st.slider("Lookback", 1, 4, 3)

sl_pts = 20.0 if pair == "ETHUSDT" else 400.0
tg_pts = 40.0 if pair == "ETHUSDT" else 800.0
max_sl = 60.0 if pair == "ETHUSDT" else 1200.0
max_tp = 80.0 if pair == "ETHUSDT" else 1600.0
max_tr = 3


def get_months(n_yrs):
  now = datetime.now(timezone.utc)
  y, m, out = now.year, now.month, []
  for _ in range(n_yrs * 12):
    m -= 1
    if m == 0:
      m, y = 12, y - 1
    out.append(f"{y}-{m:02d}")
  return sorted(out)


@st.cache_data(show_spinner=False)
def load_data(sym, n_yrs):
  dfs = []
  for ym in get_months(n_yrs):
    url = f"https://data.binance.vision/data/spot/monthly/klines/{sym}/15m/{sym}-15m-{ym}.zip"
    try:
      r = requests.get(url, timeout=15)
      if r.status_code == 200:
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
          with zf.open(zf.namelist()[0]) as f:
            dfs.append(
                pd.read_csv(
                    f,
                    header=None,
                    usecols=[0, 1, 2, 3, 4],
                    names=["t", "o", "h", "l", "c"],
                )
            )
    except Exception:
      pass
  df = pd.concat(dfs, ignore_index=True)
  df["ts"] = pd.to_numeric(df["t"]).apply(
      lambda x: x // 1_000_000 if x > 1e14 else x // 1_000
  )
  df = df.drop_duplicates("ts").sort_values("ts").reset_index(drop=True)
  for col in ["o", "h", "l", "c"]:
    df[col] = df[col].astype(float)
  df["dt"] = pd.to_datetime(df["ts"], unit="s")
  df["ema"] = df["c"].ewm(span=51, adjust=False).mean()
  return df


def check_sig(i, up_f, o, h, l, c, ema, lb, sl_v):
  for k in range(1, lb + 1):
    idx = i - k
    if idx < 52:
      break
    near = (abs(h[idx] - ema[idx]) <= sl_v) or (abs(l[idx] - ema[idx]) <= sl_v)
    if up_f and near and c[idx] < o[idx] and h[i] > h[idx]:
      return "BUY", float(h[idx])
    if (not up_f) and near and c[idx] > o[idx] and l[i] < l[idx]:
      return "SELL", float(l[idx])
  return None, None


def side_stats(df_all, side_name):
  sub = df_all[df_all["Side"] == side_name]
  n = len(sub)
  tp_n = int((sub["Out"] == "TP").sum())
  sl_n = int((sub["Out"] == "SL").sum())
  wr = round(tp_n / n * 100, 1) if n else 0.0
  pts = round(float(sub["Pts"].sum()), 1) if n else 0.0
  return {
      "Side": side_name,
      "Trades": n,
      "TP": tp_n,
      "SL": sl_n,
      "Win Rate %": wr,
      "Net Points": pts,
  }


if st.button("Run Backtest", type="primary"):
  with st.spinner("Loading data and running backtest..."):
    df = load_data(pair, int(years))
    h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
    h1["up"] = (h1["c"] > h1["c"].ewm(span=51, adjust=False).mean()).shift(1)
    h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}

    o = df["o"].tolist()
    h = df["h"].tolist()
    l = df["l"].tolist()
    c = df["c"].tolist()
    ema = df["ema"].tolist()
    days = df["dt"].dt.strftime("%Y-%m-%d").tolist()
    h1k = df["dt"].dt.floor("h").tolist()

    trades = []
    in_p = False
    side = ""
    sl = tg = 0.0
    e_day = ""
    cur_d = ""
    cnt = 0
    d_sl = d_tp = 0.0

    for i in range(55, len(df)):
      if days[i] != cur_d:
        cur_d, cnt, d_sl, d_tp = days[i], 0, 0.0, 0.0
      if in_p: