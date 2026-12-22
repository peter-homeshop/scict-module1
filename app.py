"""SCICT - Inventory Intelligence (Module 1) prototype.  Run:  streamlit run app.py"""
import io, json, os
import pandas as pd
import streamlit as st
import scict_engine as eng
import scict_views as vw
import scict_forecast as fc
import scict_briefing as fb
import scict_mapping as mp
import scict_store as sto
import scict_auth as auth

st.set_page_config(page_title="SCICT Inventory Intelligence", layout="wide")
HERE = os.path.dirname(os.path.abspath(__file__))
SAMPLE = os.path.join(HERE, "SCICT_Module1_Synthetic_Data.xlsx")

if "cfg" not in st.session_state: st.session_state["cfg"] = json.loads(json.dumps(eng.CFG))
if "alert_status" not in st.session_state: st.session_state["alert_status"] = {}
if "prov_matrix" not in st.session_state: st.session_state["prov_matrix"] = vw.provision_matrix_df(st.session_state["cfg"])
store = sto.get_store(st)
if "store_loaded" not in st.session_state:
    st.session_state["store_loaded"] = True
    try:
        _s = store.load_settings()
        if _s:
            st.session_state["cfg"].update(_s[0])
            if _s[1]: st.session_state["prov_matrix"] = pd.DataFrame(_s[1])
        if store.persistent: st.session_state["alert_status"] = store.load_statuses()
    except sto.StoreError as e: st.session_state["store_error"] = str(e)

user = auth.require_login(st)

def persist_settings():
    try: store.save_settings(st.session_state["cfg"], st.session_state["prov_matrix"].to_dict("records"))
    except sto.StoreError as e: st.warning("Settings could not be saved: " + str(e))

@st.cache_data(show_spinner="Reading and checking the data...")
def check(file_bytes):
    data = eng.load(io.BytesIO(file_bytes)); issues, score = eng.validate(data)
    return sorted(data.keys()), issues, score

@st.cache_data(show_spinner="Running the analysis...")
def analyse(file_bytes, cfg_json):
    return eng.run(eng.load(io.BytesIO(file_bytes)), json.loads(cfg_json))

@st.cache_data(show_spinner="Testing forecast methods...")
def forecast(file_bytes, cfg_json):
    res_ = analyse(file_bytes, cfg_json)
    return fc.run_forecast(eng.load(io.BytesIO(file_bytes)), res_)

# ---------------------------------------------------------------- sidebar
st.sidebar.title("SCICT")
st.sidebar.caption("Supply Chain Intelligence and Control Tower. Module 1: Inventory Intelligence. Prototype on synthetic data.")
st.sidebar.caption("Saved data: " + store.name)
auth.sidebar_box(st, user)
if st.session_state.get("store_error"): st.sidebar.warning("Database problem: " + st.session_state["store_error"])
page = st.sidebar.radio("View", auth.allowed_pages(user))
source = st.sidebar.radio("Data", ["Sample data", "Upload workbook", "Mapped data"])
if page == "Map my data":
    mp.render_page(st, eng)
    st.stop()
file_bytes = None
if source == "Sample data":
    if os.path.exists(SAMPLE):
        with open(SAMPLE, "rb") as f: file_bytes = f.read()
    else:
        st.sidebar.warning("Sample file not found next to app.py. Upload a workbook instead.")
elif source == "Mapped data":
    file_bytes = st.session_state.get("mapped_bytes")
else:
    up = st.sidebar.file_uploader("Workbook in the Module 1 template layout (.xlsx)", type=["xlsx"])
    if up is not None: file_bytes = up.getvalue()
if file_bytes is None:
    st.title("SCICT Inventory Intelligence")
    st.info("Choose the sample data, upload a workbook in the template layout, or open Map my data to load your own reports.")
    st.stop()

sheets, issues, score = check(file_bytes)
missing = [s for s in eng.REQ if s not in sheets]
if missing:
    st.error("These sheets are missing from the workbook: " + ", ".join(missing))
    st.stop()
cfg = st.session_state["cfg"]
res = analyse(file_bytes, json.dumps(cfg))
al = res["alerts"].copy(); k = vw.kpi_dict(res)
desc = res["classification"].set_index("item_code").description
al.insert(al.columns.get_loc("item_code") + 1, "description", al.item_code.map(desc))
n_err = int((issues.severity == "error").sum()) if len(issues) else 0
if n_err: st.warning(f"The data has {n_err} validation errors (data-quality score {score}). Results may be affected; see the Data quality view.")

# ---------------------------------------------------------------- Executive
if page == "Executive":
    st.title("Executive view")
    st.caption(f"Stock snapshot {k['Snapshot date']}")
    c = st.columns(5)
    c[0].metric("Health score", f"{vw.health_score(al):.0f} / 100", help="Placeholder formula: 100 minus 5 per critical, 1 per high and 0.25 per medium alert.")
    c[1].metric("Owned inventory value", vw.money(k["Owned usable inventory value"]))
    c[2].metric("Days inventory outstanding", k["Days inventory outstanding (DIO)"], help="Owned inventory value divided by average daily consumption value.")
    c[3].metric("Excess and obsolete", f"{k['Excess and obsolete as % of owned value']}%")
    c[4].metric("Critical / high alerts", f"{k['Critical alerts']} / {k['High alerts']}")
    c = st.columns(4)
    c[0].metric("Inventory turns per year", k["Inventory turns per year"])
    c[1].metric("Provision required", vw.money(k["Provision required (ageing matrix)"]))
    c[2].metric("Items at stockout risk", k["Items at stockout risk (alerts)"])
    c[3].metric("Data-quality score", score)
    st.subheader("Top risks by severity and money impact")
    st.dataframe(vw.top_risks(al, 10), hide_index=True)
    left, right = st.columns(2)
    with left:
        st.subheader("Alerts by type and severity")
        by_type = vw.alerts_by_type(al)
        st.bar_chart(by_type, color=[vw.SEV_COLORS[c] for c in by_type.columns])
    with right:
        st.subheader("Value at risk by type")
        st.bar_chart(vw.value_by_type(al))
    st.subheader("Items behind each category")
    st.dataframe(vw.category_summary(al), hide_index=True)
    cats = list(vw.category_summary(al).category) + sorted(set(vw.add_keys(al[al.type.isin(vw.INFO_TYPES)]).type_label))
    cat = st.selectbox("Open a category to see every item", cats)
    detail = vw.items_in_category(al, cat)
    st.caption(f"{len(detail)} alerts in {cat}")
    st.dataframe(detail, hide_index=True)
    st.subheader("Excess and obsolete stock")
    st.bar_chart(vw.eo_breakdown(res))
    st.caption("Value at risk is the expected shortfall at cost for stockouts, and the stock value involved for the other alert types.")

# ---------------------------------------------------------------- Planning
elif page == "Planning":
    st.title("Planning view")
    cov = res["cover"]
    t1, t2, t3, t4, t5, t6 = st.tabs(["Stockout risk", "Parameters", "Classification", "Supply and POs", "Expiry and rotation", "Forecast and safety stock"])
    with t1:
        c = st.columns(3)
        nodes = c[0].multiselect("Location", sorted(cov.node_id.unique()))
        classes = c[1].multiselect("Inventory class", sorted(cov.inventory_class.dropna().unique()))
        min_p = c[2].slider("Minimum stockout probability (%)", 0, 100, 10, 5) / 100
        tbl = vw.stockout_table(res, nodes, classes, min_p)
        st.dataframe(tbl, hide_index=True)
        so = al[al.type == "stockout_risk"]
        if len(so):
            labels = [f"{r.item_code} {r.description} at {r.node_id} ({r.severity})" for r in so.itertuples()]
            pick = st.selectbox("Explain an alert", labels)
            row = so.iloc[labels.index(pick)]
            st.write(row.why); st.write("Recommended action: " + row.recommended_action + ". Owner: " + row.owner)
    with t2:
        st.subheader("Reorder point and max level checks")
        p = al[al.type.isin(["reorder_point_low", "max_level_high"])]
        st.dataframe(vw.add_keys(p)[["severity", "type_label", "item_code", "description", "node_id", "why", "recommended_action"]], hide_index=True)
        st.caption("Recommended values based on a demand forecast are on the Forecast and safety stock tab.")
    with t3:
        st.subheader("ABC-XYZ matrix (number of items)")
        st.dataframe(res["abc_xyz_matrix"], hide_index=True)
        cls = res["classification"]
        cell = st.selectbox("Show items in cell", ["All"] + sorted(cls.cell.unique()))
        show = cls if cell == "All" else cls[cls.cell == cell]
        st.dataframe(show[["item_code", "description", "inventory_class", "annual_value", "abc", "xyz", "cv_monthly", "demand_pattern"]], hide_index=True)
    with t4:
        st.subheader("Overdue purchase orders")
        st.dataframe(vw.add_keys(al[al.type == "overdue_po"])[["severity", "item_code", "description", "node_id", "value_at_risk", "why"]], hide_index=True)
        st.subheader("Stock in transit")
        st.dataframe(vw.add_keys(al[al.type == "in_transit"])[["item_code", "description", "node_id", "value_at_risk", "why"]], hide_index=True)
    with t5:
        st.subheader("Expiry risk by lot")
        ex = res["expiry_risk"].copy()
        ex.insert(1, "description", ex.item_code.map(desc))
        st.dataframe(ex, hide_index=True)
        st.subheader("FIFO / FEFO breaches")
        rb = res["rotation_breaches"].copy(); rb["example"] = rb.example.astype(str)
        rb.insert(1, "description", rb.item_code.map(desc))
        st.dataframe(rb, hide_index=True)

    with t6:
        out = forecast(file_bytes, json.dumps(cfg)); sm = out["summary"]; rec = out["recommendations"]; fdf = out["forecasts"]
        c = st.columns(4)
        c[0].metric("Item-locations forecast", f"{sm['forecasted']} of {sm['item_locations']}", help="Items with no demand in the last 26 weeks are not forecast.")
        c[1].metric("Forecast error (WAPE)", f"{sm['weighted_wape']:.0%}", help="Weekly absolute error as a share of demand, weighted by volume, over the last 12 weeks.")
        c[2].metric("Safety stock to release", vw.money(sm["ss_released"]))
        c[3].metric("Safety stock to add", vw.money(sm["ss_added"]))
        c = st.columns(3)
        c[0].metric("Reorder points to raise", sm["raise_rop"]); c[1].metric("Reorder points to lower", sm["lower_rop"]); c[2].metric("Max levels to lower", sm["lower_max"])
        st.caption("For each item and location the tool tests seven forecast methods on the last 12 weeks, keeps the one with the smallest weekly error, and sets safety stock from that error and the service target. Recommendations are not applied automatically. The error is measured on the same weeks used to pick the method, so it is slightly optimistic.")
        opts = ["Raise reorder point", "Lower reorder point", "Raise max level", "Lower max level", "No change"]
        show = st.multiselect("Show recommendations", opts, default=opts[:4])
        r2 = rec[rec.action.apply(lambda s: any(o in s for o in show))] if show else rec
        cols = ["item_code", "description", "node_id", "lead_time_days", "forecast_per_day", "current_reorder_point", "recommended_reorder_point", "current_safety_stock", "recommended_safety_stock", "current_max", "recommended_max", "safety_stock_value_change", "action", "method"]
        st.dataframe(r2.sort_values("safety_stock_value_change", key=abs, ascending=False)[cols], hide_index=True)
        st.subheader("Forecast methods chosen")
        st.bar_chart(fdf.method.value_counts())
        if len(r2):
            labels = [f"{r.item_code} {r.description} at {r.node_id}" for r in r2.itertuples()]
            pick = st.selectbox("Look at one item: weekly demand and the backtest forecast", labels)
            row = r2.iloc[labels.index(pick)]
            d = out["detail"][f"{row.item_code}|{row.node_id}"].tail(26).reset_index(drop=True)
            st.line_chart(d)
            st.write(f"Method: {row.method}. Forecast {row.forecast_per_day} per day, weekly error {row.forecast_error_per_week}, service target {row.service_level_pct}%. Reorder point {row.current_reorder_point} now, {row.recommended_reorder_point} recommended.")

# ---------------------------------------------------------------- Finance
elif page == "Finance":
    st.title("Finance view")
    c = st.columns(4)
    c[0].metric("Owned usable value", vw.money(k["Owned usable inventory value"]))
    c[1].metric("Held (quarantine/blocked)", vw.money(k["Held (quarantine/blocked) value"]))
    c[2].metric("In transit", vw.money(k["In-transit value"]))
    c[3].metric("Consignment (not owned)", vw.money(k["Consignment value (not owned)"]))
    st.subheader("Valuation by inventory class")
    st.dataframe(res["valuation"], hide_index=True)
    st.subheader("Owned stock by age since receipt")
    st.bar_chart(vw.ageing_totals(res))
    st.caption(f"Weighted average age of stock: {res['wtd_avg_age_days']} days")
    st.subheader("Obsolescence provision")
    st.caption("Edit the matrix: each row gives the provision % for stock whose last movement was up to that many days ago.")
    mat = st.data_editor(st.session_state["prov_matrix"], num_rows="dynamic", key="prov_editor")
    st.session_state["prov_matrix"] = mat
    pv = vw.recompute_provision(res["provision"], mat)
    c = st.columns(3)
    c[0].metric("Total provision", vw.money(pv.provision.sum()))
    c[1].metric("Stock value covered", vw.money(pv.stock_value.sum()))
    c[2].metric("Provision as % of owned stock", f"{100 * pv.provision.sum() / max(pv.stock_value.sum(), 1):.1f}%")
    if auth.can(user, "settings") and st.button("Save this matrix"):
        persist_settings(); st.success("Saved in: " + store.name + ".")
    st.dataframe(pv.groupby("inventory_class")[["stock_value", "provision"]].sum().round(0).reset_index(), hide_index=True)
    st.subheader("Largest provisions")
    st.dataframe(pv.sort_values("provision", ascending=False).head(15), hide_index=True)
    st.subheader("Excess and obsolete exposure")
    st.bar_chart(vw.eo_breakdown(res))

# ---------------------------------------------------------------- Daily briefing
elif page == "Daily briefing":
    st.title("Daily briefing")
    role = st.selectbox("Briefing for", fb.ROLES)
    changes = None
    try:
        snaps = store.list_snapshots()
        prev = snaps[pd.to_datetime(snaps.snapshot_date) < pd.to_datetime(k["Snapshot date"])] if len(snaps) else snaps
        if len(prev):
            pr = prev.iloc[0]; changes = fb.changes_facts(sto.compare_alerts(store.load_snapshot_alerts(pr.id), vw.add_keys(al)), vw.add_keys(al), pr.snapshot_date)
    except sto.StoreError: changes = None
    if changes is None: st.caption("No earlier saved snapshot to compare with. Save one on the History page after each upload to see what changed.")
    facts = fb.build_facts(res, al, forecast(file_bytes, json.dumps(cfg)), role, changes)
    text = fb.template_text(facts)
    if "ai_text" not in st.session_state: st.session_state["ai_text"] = {}
    try: api_key = st.secrets.get("ANTHROPIC_API_KEY")
    except Exception: api_key = None
    if api_key:
        if st.button("Write this briefing with AI"):
            try: model = st.secrets.get("ANTHROPIC_MODEL", "claude-haiku-5-5")
            except Exception: model = "claude-haiku-5-5"
            ai_text, err = fb.ask_ai(facts, role, api_key, model)
            if ai_text: st.session_state["ai_text"][role] = ai_text
            else: st.warning(err + " The standard briefing is shown instead.")
    else:
        st.info("The briefing below is written from the numbers by fixed rules. AI wording is off. To turn it on, add ANTHROPIC_API_KEY in the app's Secrets settings; this uses paid API credits, and on a public link anyone could trigger them, so keep it off for public demos.")
    shown = st.session_state["ai_text"].get(role)
    if shown:
        st.subheader("AI-written version")
        st.markdown(shown)
        st.caption("Written by AI from the facts only, and checked so that every figure appears in the data.")
        with st.expander("Standard briefing"): st.markdown(text)
    else:
        st.subheader("Standard briefing")
        st.markdown(text)
    st.download_button("Download briefing (text)", (shown or text).encode("utf-8"), "scict_briefing.txt", "text/plain")
    with st.expander("Facts used for this briefing"): st.json(facts)

# ---------------------------------------------------------------- Alert centre
elif page == "Alert centre":
    st.title("Alert centre")
    a_all = vw.with_status(al, st.session_state["alert_status"])
    c = st.columns(5)
    sev = c[0].multiselect("Severity", vw.SEV, default=["critical", "high"])
    types = c[1].multiselect("Type", sorted(a_all.type_label.unique()))
    owners = c[2].multiselect("Owner", sorted(a_all.owner.unique()))
    nodes = c[3].multiselect("Location", sorted(a_all.node_id.unique()))
    text = c[4].text_input("Search item or text")
    stat = st.multiselect("Status", vw.STATUSES, default=["new", "acknowledged", "in progress"])
    f = vw.filter_alerts(a_all, sev, types, owners, nodes, text)
    f = f[f.status.isin(stat)] if stat else f
    st.caption(f"{len(f)} alerts shown of {len(a_all)}")
    st.dataframe(f[["alert_id", "severity", "type_label", "item_code", "description", "node_id", "value_at_risk", "owner", "status", "why"]], hide_index=True)
    st.download_button("Download shown alerts (CSV)", f.drop(columns=["alert_key"]).to_csv(index=False).encode("utf-8"), "scict_alerts.csv", "text/csv")
    if len(f):
        st.subheader("Work an alert")
        labels = [f"{r.alert_id}: {r.type_label}, {r.item_code} {r.description} at {r.node_id}" for r in f.itertuples()]
        pick = st.selectbox("Alert", labels)
        r = f.iloc[labels.index(pick)]
        st.write(r.why); st.write("Recommended action: " + r.recommended_action + ". Owner: " + r.owner)
        cur = st.session_state["alert_status"].get(r.alert_key, {"status": "new", "note": ""})
        ns = st.selectbox("Status", vw.STATUSES, index=vw.STATUSES.index(cur["status"]))
        nn = st.text_input("Note", cur["note"])
        if st.button("Save status"):
            try:
                store.save_status(r.alert_key, ns, nn, user["name"])
                st.session_state["alert_status"][r.alert_key] = {"status": ns, "note": nn}
                st.rerun()
            except sto.StoreError as e: st.error("Could not save: " + str(e))
    st.caption("Statuses are saved in: " + store.name + ".")

# ---------------------------------------------------------------- History
elif page == "History":
    st.title("History")
    st.caption("Saved data: " + store.name + ("" if store.persistent else ". Nothing is kept after you close the page. Add the database settings to keep history."))
    cur_alerts = vw.add_keys(al)
    label = st.text_input("Label for this snapshot", "sample" if source == "Sample data" else "main")
    if auth.can(user, "save_snapshot") and st.button("Save this snapshot to history"):
        try:
            store.save_snapshot(k["Snapshot date"], label, sto.kpi_dict(res["kpis"]), cur_alerts)
            st.success(f"Saved the snapshot of {k['Snapshot date']} as {label}.")
        except sto.StoreError as e: st.error(str(e))
    try: snaps = store.list_snapshots()
    except sto.StoreError as e: st.error(str(e)); snaps = pd.DataFrame()
    if len(snaps) == 0:
        st.info("No snapshots saved yet. After each upload, press the button above to keep that day's results.")
    else:
        tr = sto.kpi_trend(snaps)
        st.subheader("Saved snapshots")
        st.dataframe(tr.reset_index(), hide_index=True)
        c1, c2 = st.columns(2)
        with c1:
            st.caption("Owned inventory value"); st.line_chart(tr[["Owned usable inventory value"]])
        with c2:
            st.caption("Critical and high alerts"); st.line_chart(tr[["Critical alerts", "High alerts"]])
        st.subheader("What changed")
        labels = [f"{r.snapshot_date} {r.label} (#{r.id})" for r in snaps.itertuples()]
        pick = st.selectbox("Compare the current data with this saved snapshot", labels)
        try:
            cmpr = sto.compare_alerts(store.load_snapshot_alerts(snaps.iloc[labels.index(pick)].id), cur_alerts)
            cc = cmpr["counts"]; c = st.columns(5)
            c[0].metric("New", cc["new"]); c[1].metric("Worse", cc["worse"]); c[2].metric("Resolved", cc["resolved"]); c[3].metric("Better", cc["better"]); c[4].metric("Unchanged", cc["unchanged"])
            base = ["severity", "type", "item_code", "description", "node_id", "value_at_risk"]
            for title, key_, extra in [("New alerts", "new", []), ("Worse than before", "worse", ["was_severity", "was_value"]), ("Resolved since", "resolved", []), ("Better than before", "better", ["was_severity", "was_value"])]:
                if len(cmpr[key_]): st.subheader(title); st.dataframe(cmpr[key_][base + extra].sort_values("value_at_risk", ascending=False), hide_index=True)
        except sto.StoreError as e: st.error(str(e))

# ---------------------------------------------------------------- Data quality
elif page == "Data quality":
    st.title("Data quality")
    c = st.columns(3)
    c[0].metric("Data-quality score", score)
    c[1].metric("Errors", int((issues.severity == "error").sum()) if len(issues) else 0)
    c[2].metric("Warnings", int((issues.severity == "warning").sum()) if len(issues) else 0)
    if len(issues) == 0: st.success("No validation issues found.")
    else:
        sh = st.multiselect("Sheet", sorted(issues.sheet.unique()))
        st.dataframe(issues if not sh else issues[issues.sheet.isin(sh)], hide_index=True)
    st.caption("Row numbers refer to the row in the Excel sheet, counting the header as row 1.")

# ---------------------------------------------------------------- Settings
else:
    st.title("Settings")
    st.caption("Changes recalculate every alert and KPI.")
    c1, c2 = st.columns(2)
    with c1:
        sp = st.number_input("Stockout probability that raises an alert (0-1)", 0.05, 0.95, float(cfg["stockout_p"]), 0.05)
        od = st.number_input("Overstock limit, days of cover", 60, 1500, int(cfg["overstock_days"]), 15)
        odp = st.number_input("Overstock limit for perishables, days", 30, 720, int(cfg["overstock_days_perishable"]), 15)
        dd = st.number_input("Dead stock: days without movement", 60, 720, int(cfg["dead_days"]), 15)
    with c2:
        sr = st.number_input("Demand spike ratio (last 21 days vs previous 69)", 1.2, 6.0, float(cfg["spike_ratio"]), 0.1)
        rt = st.number_input("Reorder point tolerance (share of required)", 0.2, 1.0, float(cfg["rop_tolerance"]), 0.05)
        mc = st.number_input("Max level limit, days of demand", 60, 720, int(cfg["max_cover_days"]), 15)
        eh = st.number_input("Expiry look-ahead, days", 30, 365, int(cfg["expiry_horizon"]), 15)
    b1, b2 = st.columns(2)
    if b1.button("Apply settings"):
        cfg.update(stockout_p=sp, overstock_days=int(od), overstock_days_perishable=int(odp), dead_days=int(dd), spike_ratio=sr, rop_tolerance=rt, max_cover_days=int(mc), expiry_horizon=int(eh))
        persist_settings(); st.rerun()
    if b2.button("Reset to defaults"):
        st.session_state["cfg"] = json.loads(json.dumps(eng.CFG)); persist_settings(); st.rerun()
