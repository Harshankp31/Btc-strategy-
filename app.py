# --- TAB 2: BACKTEST (FLEXIBLE) ---
    with tab2:
        trades = []
        in_trade = False
        side = None
        entry = sl = tg = 0.0
        entry_time = None

        for i in range(55, len(df_15m)):
            row = df_15m.iloc[i]
            prev = df_15m.iloc[i - 1]

            past_1h = df_1h[df_1h["timestamp"] <= (row["timestamp"] - 3600)]
            if len(past_1h) < 52:
                continue
            h1 = past_1h.iloc[-1]
            h1_trend = "UP" if h1["close"] > h1["ema51"] else "DOWN"

            if in_trade:
                if side == "BUY":
                    if row["low"] <= sl:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": entry, "Result": "SL", "Points": -SL_PTS})
                        in_trade = False
                    elif row["high"] >= tg:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "BUY", "Entry": entry, "Result": "TARGET", "Points": TG_PTS})
                        in_trade = False
                elif side == "SELL":
                    if row["high"] >= sl:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": entry, "Result": "SL", "Points": -SL_PTS})
                        in_trade = False
                    elif row["low"] <= tg:
                        trades.append({"Entry Time": entry_time, "Exit Time": row["dt"], "Side": "SELL", "Entry": entry, "Result": "TARGET", "Points": TG_PTS})
                        in_trade = False
            else:
                prev_red = prev["close"] < prev["open"]
                prev_green = prev["close"] > prev["open"]
                close_below_ema = prev["close"] < prev["ema51"]
                close_above_ema = prev["close"] > prev["ema51"]

                if h1_trend == "UP" and prev_red and close_below_ema and row["high"] > prev["high"]:
                    in_trade = True
                    side = "BUY"
                    entry = prev["high"]
                    sl = entry - SL_PTS
                    tg = entry + TG_PTS
                    entry_time = row["dt"]
                elif h1_trend == "DOWN" and prev_green and close_above_ema and row["low"] < prev["low"]:
                    in_trade = True
                    side = "SELL"
                    entry = prev["low"]
                    sl = entry + SL_PTS
                    tg = entry - TG_PTS
                    entry_time = row["dt"]

        st.caption(f"15m candles analyzed: {len(df_15m)} | 1H candles analyzed: {len(df_1h)}")

        if trades:
            res_df = pd.DataFrame(trades)
            total_trades = len(res_df)
            wins = len(res_df[res_df["Result"] == "TARGET"])
            losses = len(res_df[res_df["Result"] == "SL"])
            win_rate = (wins / total_trades) * 100
            net_points = res_df["Points"].sum()

            m1, m2, m3, m4 = st.columns(4)
            m1.metric("Completed Trades", total_trades)
            m2.metric("Target / SL", f"{wins} / {losses}")
            m3.metric("Win Rate", f"{win_rate:.1f}%")
            m4.metric("Net Points", f"{net_points:+,.1f}")

            st.dataframe(res_df.iloc[::-1], use_container_width=True)
        else:
            st.warning("No completed trades found. Try testing smaller SL/Target points or check if signals triggered near the latest candle.")