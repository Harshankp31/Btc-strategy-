st.subheader("BUY vs SELL Comparison")
        rows = []
        for s_name in ["BUY", "SELL"]:
            sub = res[res["Side"] == s_name]
            w_cnt = int((sub["Out"] == "TP").sum())
            l_cnt = int((sub["Out"] == "SL").sum())
            wr = round(w_cnt / len(sub) * 100, 1) if len(sub) else 0.0
            pts = round(float(sub["Pts"].sum()), 1) if len(sub) else 0.0
            rows.append({"Side": s_name, "Trades": len(sub), "TP": w_cnt, "SL": l_cnt, "Win Rate %": wr, "Net Points": pts})
        st.dataframe(pd.DataFrame(rows), hide_index=True, use_container_width=True)