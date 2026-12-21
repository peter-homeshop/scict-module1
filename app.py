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
if st.session_state.get("store_error"): st.sidebar.warning("Database problem: " + st.session_state["store_error"])
page = st.sidebar.radio("View", ["Executive", "Planning", "Finance", "Daily briefing", "Alert centre", "History", "Data quality", "Map my data", "Settings"])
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
    st.error("These
