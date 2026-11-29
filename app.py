import io, zipfile
from datetime import datetime, timezone
import pandas as pd, requests, streamlit as st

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


def api_klines(days_back=365):
  end_ms = int(datetime.now(timezone.utc).timestamp() * 1000)
  start_ms = end_ms - days_back * 86400 * 1000
  rows, cur = [], start_ms
  u = "https://api.binance.com/api/v3/klines"
  while cur < end_ms:
    p = {"symbol": PAIR, "interval": "15m", "startTime": cur, "limit": 1000}
    r = requests.get(u, params=p, timeout=15)
    if r.status_code != 200:
      break
    data = r.json()
    if not data:
      break
    for x in data:
      rows.append([x[0], x[1], x[2], x[3], x[4]])
    last_t = int(data[-1][0])
    if last_t <= cur or len(data) < 1000:
      break
    cur = last_t + 1
  cols = ["t", "o", "h", "l", "c"]
  return pd.DataFrame(rows, columns=cols) if rows else pd.DataFrame()


@st.cache_data(show_spinner=False)
def load_eth(n_yrs):
  dfs = []
  cols = ["t", "o", "h", "l", "c"]
  for ym in months_list(n_yrs):
    url = "https://data.binance.vision/data/spot/monthly/klines/" + PAIR + "/15m/" + PAIR + "-15m-" + ym + ".zip"
    try:
      r = requests.get(url, timeout=15)
      if r.status_code == 200:
        zf = zipfile.ZipFile(io.BytesIO(r.content))
        with zf.open(zf.namelist()[0]) as f:
          dfs.append(pd.read_csv(f, header=None, usecols=[0, 1, 2, 3, 4], names=cols))
    except Exception:
      pass
  if not dfs:
    ap = api_klines(min(n_yrs * 365, 365))
    if not ap.empty:
      dfs.append(ap)
  if not dfs:
    return pd.DataFrame()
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