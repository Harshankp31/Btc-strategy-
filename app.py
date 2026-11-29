import io
import zipfile
from datetime import datetime, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="ETH 21 EMA", layout="wide")
st.title("ETH 21 EMA — SL 20 / TP 60")

EMA_LEN = 21
PAIR = "ETHUSDT"
SL_PTS = 20.0
TG_PTS = 60.0
MAX_SL = 60.0
MAX_TP = 120.0
MAX_TR = 3

years = st.selectbox("Years", [1, 2, 3, 5], index=0)
lookback = st.slider("Lookback", 1, 4, 3)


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
    url = (
        f"https://data.binance.vision/data/spot/monthly/klines/"
        f"{PAIR}/15m/{PAIR}-15m-{ym}.zip"
    )
    try:
      r = requests.get(url, timeout=15)
      if r.status_code == 200:
        with zipfile.ZipFile(io.BytesIO(r.content)) as zf:
          with zf.open(zf.namelist()[0]) as f:
            d = pd.read_csv(f, header=None, usecols=[0, 1, 2, 3, 4], names=cols)
            dfs.append(d)
    except Exception:
      pass
  if not