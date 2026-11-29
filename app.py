import io
import zipfile
from datetime import datetime, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="ETH 21 EMA BUY vs SELL", layout="wide")
st.title("ETH Strategy (21 EMA) — BUY vs SELL")

EMA_LEN = 21
PAIR = "ETHUSDT"
SL_PTS = 20.0
TG_PTS = 40.0
MAX_SL = 60.0
MAX_TP = 80.0
MAX_TR = 3

years = st.selectbox("Years", [1, 2, 3, 5], index=3)
lookback = st.slider("Lookback Candles", 1, 4, 3)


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
def load_eth_data(n_yrs):
  dfs = []
  for ym in get_months(n_yrs):
    url = f"https://data.binance.vision/data/spot/monthly/klines/{PAIR}/15m/{PAIR}-15m-{ym}.zip"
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
  df["ema21"] = df["c"].ewm(span=EMA_LEN, adjust=False).mean()
  return df


def check_sig(i, up_f, o, h, l, c, ema21, lb, sl_v):
  for k in range(1, lb + 1):
    idx = i - k
    if idx < EMA_LEN + 2:
      break
    near = (abs(h[idx] - ema21[idx]) <= sl_v) or (
        abs(l[idx] - ema21[idx]) <= sl_v
    )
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


if st.button("Run ETH 21 EMA Backtest", type="primary"):
  with st.spinner("Loading ETH 15m data and running backtest..."):
    df = load_eth_data(int(years))
    h1 = df.set_index("dt").resample("1h").agg({"c": "last"}).dropna()
    h1["up"] = (
        h1["c"] > h1["c"].ewm(span=EMA_LEN, adjust=False).mean()
    ).shift(1)
    h1_map = {pd.Timestamp(k): bool(v) for k, v in h1["up"].dropna().items()}

    o = df["o"].tolist()
    h = df["h"].tolist()
    l = df["l"].tolist()
    c = df["c"].tolist()
    ema21 = df["ema21"].tolist()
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

      sig_side, sig_px = check_sig(
          i, up_f, o, h, l, c, ema21, int(lookback), SL_PTS
      )
      if sig_side == "BUY":
        in_p, side = True, "BUY"
        sl, tg = sig_px - SL_PTS, sig_px + TG_PTS
        e_day, cnt = days[i], cnt + 1
      elif sig_side == "SELL":
        in_p, side = True, "SELL"
        sl, tg = sig_px + SL_PTS, sig_px - TG_PTS
        e_day, cnt = days[i], cnt + 1

  res = pd.DataFrame(trades)
  if res.empty:
    st.warning("No trades found.")
  else:
    tot_tp = int((res["Out"] == "TP").sum())
    c1, c2, c3 = st.columns(3)
    c1.metric("Total ETH Trades", len(res))
    c2.metric("Overall Win Rate %", round(tot_tp / len(res) * 100, 1))
    c3.metric("Total Net Points", round(float(res["Pts"].sum()), 1))

    st.subheader("ETH 21 EMA — BUY vs SELL")
    comp = pd.DataFrame([side_stats(res, "BUY"), side_stats(res, "SELL")])
    st.dataframe(comp, hide_index=True, use_container_width=True)

    col1, col2 = st.columns(2)
    with col1:
      st.subheader("Top 10 BUY Days (ETH)")
      b_day = (
          res[res["Side"] == "BUY"]
          .groupby("Date", as_index=False)["Pts"]
          .sum()
          .sort_values("Pts", ascending=False)
      )
      st.dataframe(b_day.head(10), hide_index=True, use_container_width=True)
    with col2:
      st.subheader("Top 10 SELL Days (ETH)")
      s_day = (
          res[res["Side"] == "SELL"]
          .groupby("Date", as_index=False)["Pts"]
          .sum()
          .sort_values("Pts", ascending=False)
      )
      st.dataframe(s_day.head(10), hide_index=True, use_container_width=True)