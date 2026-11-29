from datetime import datetime, timedelta, timezone
import pandas as pd
import requests
import streamlit as st

st.set_page_config(page_title="ETH 21 EMA Backtest — Fees & Slippage", layout="wide")
st.title("ETH — 21 EMA Strategy Backtest (Fees, Slippage & Daily SL Limit)")

TARGET_RR = 2.5

years_opt = st.selectbox("Target History (Years)", [1, 2, 3, 5], index=3)
tf_opt = st.selectbox("Candle Timeframe", ["3m", "15m", "1h"], index=1)
chunk_days = st.slider("Fetch Chunk Size (Days)", 7, 30, 15, step=1)
ema_len = st.slider("EMA Length", 5, 100, 21, step=1)
sl_lookback = st.slider("Swing SL Lookback Bars", 2, 20, 5, step=1)

col_f1, col_f2, col_f3, col_f4, col_f5 = st.columns(5)
fee_pct_side = col_f1.number_input(
    "Fee % (Per Side)",
    min_value=0.0,
    max_value=1.0,
    value=0.05,
    step=0.01,
    format="%.3f",
)
slip_pts_side = col_f2.number_input(
    "Slippage (pts / side)",
    min_value=0.0,
    max_value=50.0,
    value=0.5,
    step=0.1,
    format="%.2f",
)
min_sl = col_f3.number_input("Min SL (pts)", min_value=1.0, value=15.0, step=2.0)
max_sl = col_f4.number_input(
    "Max SL Cap (pts)", min_value=20.0, value=400.0, step=10.0
)
daily_sl_limit = col_f5.number_input(
    "Daily SL Limit", min_value=1, max_value=50, value=4, step=1
)

col_c1, col_c2, col_c3 = st.columns([1, 1, 1])
cap_start = col_c1.number_input(
    "Virtual Capital ($)", min_value=100.0, value=10000.0, step=500.0
)
qty_eth = col_c2.number_input(
    "Total Qty (ETH)", min_value=0.01, value=1.0, step=0.1
)
run_btn = col_c3.button("Fetch & Run ETH 21 EMA Backtest", type="primary")


def normalize_3m(rows):
  if not rows:
    return pd.DataFrame(columns=["dt", "o", "h", "l", "c"])
  raw = pd.DataFrame(rows)
  raw["dt"] = pd.to_datetime(raw["dt"], errors="coerce", utc=True).dt.tz_convert(
      None
  )
  for col in ["o", "h", "l", "c"]:
    raw[col] = pd.to_numeric(raw[col], errors="coerce")
  raw = (
      raw.dropna(subset=["dt", "o", "h", "l", "c"])
      .sort_values("dt")
      .drop_duplicates("dt")
  )
  if raw.empty:
    return pd.DataFrame(columns=["dt", "o", "h", "l", "c"])
  return (
      raw.set_index("dt")
      .resample("3min")
      .agg({"o": "first", "h": "max", "l": "min", "c": "last"})
      .dropna()
      .reset_index()
  )


def resample_tf(df_3m: pd.DataFrame, tf_str: str) -> pd.DataFrame:
  if df_3m.empty or tf_str == "3m":
    return df_3m.copy()
  rule_map = {"15m": "15min", "1h": "1h"}
  rule = rule_map.get(tf_str, "15min")
  return (
      df_3m.set_index("dt")
      .resample(rule)
      .agg({"o": "first", "h": "max", "l": "min", "c": "last"})
      .dropna()
      .reset_index()
  )


@st.cache_data(ttl=300, show_spinner=False)
def fetch_delta_eth_multi_year(n_years: int, step_days: int):
  end_dt = datetime.now(timezone.utc)
  start_dt = end_dt - timedelta(days=int(n_years) * 365)
  endpoints = [
      "https://api.india.delta.exchange/v2/history/candles",
      "https://api.delta.exchange/v2/history/candles",
  ]
  symbols = ["ETHUSD", "ETHUSDT"]

  active_url = None
  active_sym = None
  for u in endpoints:
    for sym in symbols:
      try:
        probe = requests.get(
            u,
            params={
                "symbol": sym,
                "resolution": "3m",
                "start": int((end_dt - timedelta(days=2)).timestamp()),
                "end": int(end_dt.timestamp()),
            },
            timeout=10,
        )
        if probe.status_code == 200 and ((probe.json() or {}).get("result") or []):
          active_url = u
          active_sym = sym
          break
      except Exception:
        continue
    if active_url is not None:
      break

  if active_url is None or active_sym is None:
    return (
        pd.DataFrame(columns=["dt", "o", "h", "l", "c"]),
        "Delta ETH endpoint reachable nathi",
    )

  all_rows = []
  cur_end = end_dt
  max_chunks = (int(n_years) * 365 // max(1, int(step_days))) + 2
  empty_streak = 0

  for _ in range(max_chunks):
    if cur_end <= start_dt:
      break
    cur_start = max(start_dt, cur_end - timedelta(days=int(step_days)))
    try:
      r = requests.get(
          active_url,
          params={
              "symbol": active_sym,
              "resolution": "3m",
              "start": int(cur_start.timestamp()),
              "end": int(cur_end.timestamp()),
          },
          timeout=10,
      )
      arr = ((r.json() or {}).get("result") or []) if r.status_code == 200 else []
    except Exception:
      arr = []

    if not arr:
      empty_streak += 1
      if empty_streak >= 3:
        break
    else:
      empty_streak = 0
      for x in arr:
        if isinstance(x, dict) and "time" in x:
          all_rows.append({
              "dt": pd.to_datetime(int(x["time"]), unit="s", utc=True),
              "o": x.get("open"),
              "h": x.get("high"),
              "l": x.get("low"),
              "c": x.get("close"),
          })
    cur_end = cur_start

  df = normalize_3m(all_rows)
  if df.empty:
    return df, "No 3m ETH candles returned"
  span_days = (df["dt"].max() - df["dt"].min()).total_seconds() / 86400.0
  return (
      df,
      f"Delta ({active_url.split('/')[2]} | {active_sym}) | Actual Span:"
      f" {span_days:.1f} days",
  )


def calc_streak_and_dd_days(logs_df: pd.DataFrame):
  if logs_df.empty:
    return 0, 0.0, 0.0

  cur_loss_streak = 0
  max_loss_streak = 0
  cur_streak_start = None
  max_streak_days = 0.0

  peak_pnl = 0.0
  peak_dt = None
  max_dd_days = 0.0

  for _, row in logs_df.iterrows():
    dt_val = row["_dt"]
    pnl_val = float(row["Net PnL ($)"])
    cum_pnl_val = float(row["Cum PnL ($)"])

    if pnl_val < 0:
      if cur_loss_streak == 0:
        cur_streak_start = dt_val
      cur_loss_streak += 1
      if cur_loss_streak > max_loss_streak:
        max_loss_streak = cur_loss_streak
      if cur_streak_start is not None:
        s_days = (dt_val - cur_streak_start).total_seconds() / 86400.0
        if s_days > max_streak_days:
          max_streak_days = s_days
    else:
      cur_loss_streak = 0
      cur_streak_start = None

    if peak_dt is None or cum_pnl_val >= peak_pnl:
      peak_pnl = cum_pnl_val
      peak_dt = dt_val
    else:
      d_days = (dt_val - peak_dt).total_seconds() / 86400.0
      if d_days > max_dd_days:
        max_dd_days = d_days

  return max_loss_streak, round(max_streak_days, 1), round(max_dd_days, 1)


def run_ema21_backtest(
    df_tf: pd.DataFrame,
    ema_period: int,
    lb_bars: int,
    sl_min: float,
    sl_max: float,
    max_daily_sl: int,
    start_bal: float,
    qty: float,
    fee_pct: float,
    slip_pts: float,
):
  min_bars = max(ema_period + 5, lb_bars + 5)
  if df_tf is None or len(df_tf) < min_bars:
    return pd.DataFrame(), float(start_bal), 0.0, 0.0, 0, 0.0, 0.0, 0.0

  work = df_tf.copy()
  work["ema"] = work["c"].ewm(span=int(ema_period), adjust=False).mean()

  h = work["h"].tolist()
  l = work["l"].tolist()
  c = work["c"].tolist()
  ema_vals = work["ema"].tolist()
  dt_list = work["dt"].tolist()
  dt_str = work["dt"].dt.strftime("%Y-%m-%d %H:%M").tolist()
  day_str_list = work["dt"].dt.strftime("%Y-%m-%d").tolist()

  logs = []
  bal = float(start_bal)
  peak_bal = float(start_bal)
  max_dd_usd = 0.0

  cum_pnl = 0.0
  peak_pnl = 0.0
  max_dd_pnl = 0.0
  total_fees_paid = 0.0

  in_pos = False
  side = ""
  exec_entry_px = 0.0
  sl_px = 0.0
  tp_px = 0.0

  cur_day = ""
  daily_sl_hits = 0

  fee_rate = float(fee_pct) / 100.0
  slip_val = float(slip_pts)
  trade_qty = float(qty)
  sl_cap_daily = int(max_daily_sl)

  def close_trade(idx_i, exit_lbl, exit_px_raw):
    nonlocal bal, peak_bal, max_dd_usd, cum_pnl, peak_pnl, max_dd_pnl, total_fees_paid, in_pos, daily_sl_hits
    if side == "BUY":
      eff_exit = float(exit_px_raw) - slip_val
      raw_pts = eff_exit - exec_entry_px
    else:
      eff_exit = float(exit_px_raw) + slip_val
      raw_pts = exec_entry_px - eff_exit

    gross_pnl = raw_pts * trade_qty
    trade_fee = (
        (exec_entry_px * trade_qty) + (eff_exit * trade_qty)
    ) * fee_rate
    net_pnl = gross_pnl - trade_fee

    total_fees_paid += trade_fee
    bal += net_pnl
    cum_pnl += net_pnl

    if bal > peak_bal:
      peak_bal = bal
    dd_usd = peak_bal - bal
    if dd_usd > max_dd_usd:
      max_dd_usd = dd_usd

    if cum_pnl > peak_pnl:
      peak_pnl = cum_pnl
    dd_pnl = peak_pnl - cum_pnl
    if dd_pnl > max_dd_pnl:
      max_dd_pnl = dd_pnl

    if exit_lbl == "SL":
      daily_sl_hits += 1

    in_pos = False

    logs.append({
        "_dt": dt_list[idx_i],
        "Time": dt_str[idx_i],
        "Side": side,
        "Qty": round(trade_qty, 4),
        "Entry": round(exec_entry_px, 2),
        "SL": round(sl_px, 2),
        "TP (1:2.5)": round(tp_px, 2),
        "Exit": exit_lbl,
        "DaySLs": daily_sl_hits,
        "Pts": round(raw_pts, 2),
        "Fee ($)": round(trade_fee, 2),
        "Net PnL ($)": round(net_pnl, 2),
        "Cum PnL ($)": round(cum_pnl, 2),
        "DD ($)": round(dd_usd, 2),
        "Balance ($)": round(bal, 2),
    })

  for i in range(min_bars, len(work)):
    d_key = day_str_list[i]
    if d_key != cur_day:
      cur_day = d_key
      daily_sl_hits = 0

    if in_pos:
      if side == "BUY":
        if l[i] <= sl_px:
          close_trade(i, "SL", sl_px)
          continue
        if h[i] >= tp_px:
          close_trade(i, "TP_1:2.5", tp_px)
          continue
      else:
        if h[i] >= sl_px:
          close_trade(i, "SL", sl_px)
          continue
        if l[i] <= tp_px:
          close_trade(i, "TP_1:2.5", tp_px)
          continue
      continue

    if daily_sl_hits >= sl_cap_daily:
      continue

    cross_up = (c[i - 1] <= ema_vals[i - 1]) and (c[i] > ema_vals[i])
    cross_dn = (c[i - 1] >= ema_vals[i - 1]) and (c[i] < ema_vals[i])

    if cross_up:
      ep = float(c[i])
      sw_low = float(min(l[max(0, i - lb_bars) : i + 1]))
      raw_d = ep - sw_low
      if raw_d >= sl_min:
        d_use = min(sl_max, raw_d)
        in_pos, side = True, "BUY"
        exec_entry_px = ep + slip_val
        sl_px = ep - d_use
        tp_px = ep + d_use * TARGET_RR

    elif cross_dn:
      ep = float(c[i])
      sw_high = float(max(h[max(0, i - lb_bars) : i + 1]))
      raw_d = sw_high - ep
      if raw_d >= sl_min:
        d_use = min(sl_max, raw_d)
        in_pos, side = True, "SELL"
        exec_entry_px = ep - slip_val
        sl_px = ep + d_use
        tp_px = ep - d_use * TARGET_RR

  out_df = pd.DataFrame(logs)
  max_ls, max_ls_days, max_dd_days = calc_streak_and_dd_days(out_df)
  return (
      out_df,
      bal,
      max_dd_pnl,
      max_dd_usd,
      max_ls,
      max_ls_days,
      max_dd_days,
      total_fees_paid,
  )


if run_btn:
  with st.spinner("Fetching multi-chunk Delta ETH history..."):
    df_3m, info_msg = fetch_delta_eth_multi_year(
        int(years_opt), int(chunk_days)
    )

  if df_3m.empty:
    st.error(f"ETH data load nathi thayo: {info_msg}")
    st.stop()

  df_tf = resample_tf(df_3m, tf_opt)
  (
      res,
      end_bal,
      max_dd_pnl,
      max_dd_usd,
      max_ls,
      max_ls_days,
      max_dd_days,
      total_fees_paid,
  ) = run_ema21_backtest(
      df_tf,
      int(ema_len),
      int(sl_lookback),
      float(min_sl),
      float(max_sl),
      int(daily_sl_limit),
      float(cap_start),
      float(qty_eth),
      float(fee_pct_side),
      float(slip_pts_side),
  )
  st.caption(
      f"{info_msg} | TF: {tf_opt} | EMA: {ema_len} | From"
      f" {df_tf['dt'].min().strftime('%Y-%m-%d %H:%M')} to"
      f" {df_tf['dt'].max().strftime('%Y-%m-%d %H:%M')} | Bars: {len(df_tf)}"
  )

  if res.empty:
    st.warning("Aa ETH 21 EMA backtest ma koi closed trade malya nathi.")
    st.stop()

  wins = int((res["Net PnL ($)"] > 0).sum())
  c1, c2, c3, c4, c5 = st.columns(5)
  c1.metric("Total Trades", len(res))
  c2.metric("Win Rate %", round(wins / len(res) * 100, 1))
  c3.metric("Net PnL ($)", round(float(res["Net PnL ($)"].sum()), 2))
  c4.metric("Final Balance ($)", round(end_bal, 2))
  c5.metric("Max Drawdown ($)", round(max_dd_usd, 2))

  d1, d2, d3, d4 = st.columns(4)
  d1.metric("Max Loss Streak (Trades)", max_ls)
  d2.metric("Max Loss Streak (Days)", max_ls_days)
  d3.metric("Max DD Duration (Days)", max_dd_days)
  d4.metric("Total Fees ($)", round(total_fees_paid, 2))

  st.subheader("ETH 21 EMA Cumulative PnL Curve ($)")
  st.line_chart(res.set_index("Time")["Cum PnL ($)"])

  st.subheader("ETH 21 EMA Trade Log")
  st.dataframe(
      res.drop(columns=["_dt"]).tail(60), hide_index=True, use_container_width=True
  )