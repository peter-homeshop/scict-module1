"""
SCICT Module 1 - column mapping (prototype v0.1)
Lets someone load their own report layouts: suggests which report column feeds each standard field,
suggests how their status/type words map to the standard words, then builds the Module 1 workbook.
The logic has no Streamlit imports; render_page(st, eng) is the screen.
"""
import io, json, re, difflib, warnings
import numpy as np, pandas as pd

TEMPLATES = ["Item_Master", "Nodes", "Links", "1_StockOnHand", "2_Consumption", "3_Replenishment", "4_PurchaseOrders"]
# (field, required, type)  type: text | number | date | enum
SPEC = {
 "Item_Master": [("item_code","Y","text"),("description","Y","text"),("inventory_class","Y","enum"),("category","N","text"),("uom","Y","text"),("unit_cost","Y","number"),("tracking_mode","Y","enum"),("shelf_life_days","N","number"),("storage_condition","N","enum"),("ownership","Y","enum"),("demand_type","N","enum"),("criticality","N","enum"),("ved_class","N","enum"),("primary_supplier_id","N","text")],
 "Nodes": [("node_id","Y","text"),("node_name","Y","text"),("layer","Y","enum"),("country","N","text"),("region","N","text"),("operator_type","N","enum"),("latitude","N","number"),("longitude","N","number")],
 "Links": [("from_node_id","Y","text"),("to_node_id","Y","text"),("transport_mode","N","enum"),("lead_time_days","Y","number"),("distance_km","N","number"),("cost_per_unit","N","number")],
 "1_StockOnHand": [("snapshot_date","Y","date"),("node_id","Y","text"),("item_code","Y","text"),("batch_lot","N","text"),("serial_no","N","text"),("status","Y","enum"),("quantity","Y","number"),("uom","Y","text"),("unit_cost","Y","number"),("bin_location","N","text"),("receipt_date","N","date"),("manufacture_date","N","date"),("expiry_date","N","date")],
 "2_Consumption": [("transaction_date","Y","date"),("node_id","Y","text"),("item_code","Y","text"),("transaction_type","Y","enum"),("quantity","Y","number"),("uom","N","text"),("batch_lot","N","text"),("order_ref","N","text"),("cost_centre","N","text"),("customer_id","N","text")],
 "3_Replenishment": [("node_id","Y","text"),("item_code","Y","text"),("policy","N","enum"),("min_qty","N","number"),("max_qty","N","number"),("reorder_point","N","number"),("safety_stock","N","number"),("moq","N","number"),("order_multiple","N","number"),("lead_time_days","Y","number"),("review_period_days","N","number"),("primary_supplier_id","N","text"),("service_level_target","N","number")],
 "4_PurchaseOrders": [("po_number","Y","text"),("po_line","Y","number"),("supplier_id","Y","text"),("item_code","Y","text"),("destination_node_id","Y","text"),("order_date","Y","date"),("due_date","Y","date"),("ordered_qty","Y","number"),("received_qty","N","number"),("uom","N","text"),("unit_price","N","number"),("status","Y","enum"),("last_receipt_date","N","date")],
}
CLASSES = "raw_material component wip finished_good trade_good mro_spare consumable perishable regulated returnable consignment returns project_stock".split()
ALLOWED = {
 ("Item_Master","inventory_class"): CLASSES, ("Item_Master","tracking_mode"): ["none","batch","serial"], ("Item_Master","ownership"): ["own","consignment","customer_owned"],
 ("Item_Master","storage_condition"): ["ambient","cold_chain","hazardous","controlled"], ("Item_Master","demand_type"): ["regular","intermittent","seasonal","project"],
 ("Item_Master","criticality"): ["A","B","C"], ("Item_Master","ved_class"): ["V","E","D"],
 ("Nodes","layer"): ["supplier_t2","supplier_t1","port_hub","plant","dc","store","point_of_use","customer"], ("Nodes","operator_type"): ["own","third_party","vmi"],
 ("Links","transport_mode"): ["road","sea","air","rail","pipeline"],
 ("1_StockOnHand","status"): ["available","blocked","quarantine","in_transit","reserved"],
 ("2_Consumption","transaction_type"): ["issue","sale","production_consumption","transfer_out","scrap","adjustment"],
 ("3_Replenishment","policy"): ["reorder_point","min_max","periodic_review","kanban","mrp"],
 ("4_PurchaseOrders","status"): ["open","partial","closed","cancelled"],
}
ALIASES = {
 "item_code":["item","item no","item number","item id","sku","material","material no","material number","part","part no","part number","product","product code","article","article number","stock code"],
 "description":["item description","material description","product name","name","desc","item name","part description","description"],
 "inventory_class":["item type","material type","class","item class","stock type","product type"],
 "category":["category","product group","material group","item group","group"],
 "uom":["unit","unit of measure","uom","base unit","base uom","measure","units","unit of measurement"],
 "unit_cost":["cost","std cost","standard cost","unit cost","moving average price","avg cost","average cost","price per unit","valuation price","cost price"],
 "tracking_mode":["tracking","batch managed","tracking mode","lot tracked","serial tracked","batch tracking"],
 "shelf_life_days":["shelf life","shelf life days","total shelf life","sled","shelf life (days)"],
 "storage_condition":["storage","storage condition","storage conditions","storage type","temperature class"],
 "ownership":["ownership","owner","stock ownership","special stock","stock owner"],
 "demand_type":["demand type","demand pattern"], "criticality":["criticality","critical","importance","criticality class"], "ved_class":["ved","ved class"],
 "primary_supplier_id":["supplier","vendor","vendor no","vendor number","supplier id","supplier code","main supplier","primary supplier","preferred vendor","vendor id"],
 "node_id":["location","location code","location id","site","plant","plant code","warehouse","warehouse code","whse","storage location","branch","depot","dc","site code"],
 "node_name":["location name","site name","plant name","warehouse name","name","node name"],
 "layer":["location type","type","node type","layer","site type","facility type"],
 "country":["country","country code"], "region":["region","province","state","area"],
 "operator_type":["operator","operated by","operator type","managed by"], "latitude":["lat","latitude"], "longitude":["lon","lng","long","longitude"],
 "from_node_id":["from","from location","origin","source","ship from","from site","from node"], "to_node_id":["to","to location","destination","dest","ship to","to site","to node"],
 "transport_mode":["mode","transport mode","shipping mode","transport"],
 "lead_time_days":["lead time","lead time days","lt","lead time (days)","planned delivery time","delivery lead time","transit time"],
 "distance_km":["distance","distance km","km"], "cost_per_unit":["freight cost","cost per unit","transport cost","shipping cost"],
 "snapshot_date":["snapshot date","stock date","as of","as at","report date","inventory date","key date","date"],
 "batch_lot":["batch","lot","lot no","lot number","batch no","batch number"], "serial_no":["serial","serial no","serial number"],
 "status":["status","stock status","state","po status","order status","line status","stock type"],
 "quantity":["qty","quantity","on hand","qty on hand","stock qty","quantity on hand","unrestricted stock","available qty","stock","units"],
 "bin_location":["bin","bin location","storage bin","slot"],
 "receipt_date":["receipt date","received date","goods receipt date","gr date","date received","arrival date","last receipt"],
 "manufacture_date":["manufacture date","production date","mfg date","date of manufacture","manufactured"],
 "expiry_date":["expiry date","expiration date","exp date","best before","sled date","use by","expiry"],
 "transaction_date":["posting date","transaction date","date","movement date","issue date","document date","doc date"],
 "transaction_type":["movement type","transaction type","type","movement","txn type","document type"],
 "order_ref":["order","order no","order number","reference","document","doc no","work order","sales order","ref"],
 "cost_centre":["cost center","cost centre","cost ctr","department","dept"], "customer_id":["customer","customer id","customer no","sold to","client"],
 "policy":["policy","planning policy","replenishment policy","mrp type","reorder policy"],
 "min_qty":["min","min qty","minimum","minimum stock","min stock","min level"], "max_qty":["max","max qty","maximum","maximum stock","max stock","max level"],
 "reorder_point":["reorder point","rop","reorder level","reorder pt","re-order point"], "safety_stock":["safety stock","ss","buffer stock","safety"],
 "moq":["moq","min order qty","minimum order quantity","min order quantity","minimum lot size"],
 "order_multiple":["order multiple","rounding value","rounding","lot multiple","pack size","multiple"],
 "review_period_days":["review period","review days","review interval"],
 "service_level_target":["service level","service level target","target service level","fill rate target"],
 "po_number":["po","po number","po no","purchase order","purchase order number","purchasing document","order number"],
 "po_line":["po line","line","line no","po item","line number"],
 "supplier_id":["supplier","vendor","vendor no","vendor number","supplier id","supplier code","vendor id"],
 "destination_node_id":["destination","receiving plant","receiving location","ship to","plant","delivery location","warehouse","deliver to","receiving site"],
 "order_date":["order date","po date","date ordered","created on","creation date","document date"],
 "due_date":["due","due on","due date","delivery date","promised date","required date","expected date","eta","scheduled delivery date","need by"],
 "ordered_qty":["order qty","ordered qty","ordered quantity","po qty","quantity ordered","qty ordered","order quantity"],
 "received_qty":["received qty","received quantity","gr qty","delivered qty","qty received","goods received"],
 "unit_price":["price","unit price","net price","po price","buy price"],
 "last_receipt_date":["last receipt date","last gr date","last received","last delivery date"],
}
VAL_SYN = {
 ("1_StockOnHand","status"): {"available":["unrestricted","available","free","free stock","on hand","released","ok","good","usable"],"quarantine":["quality inspection","qi","quarantine","inspection","qa hold","quality hold"],"blocked":["blocked","block","hold","locked","restricted"],"in_transit":["in transit","transit","stock in transit","on the way"],"reserved":["reserved","allocated","committed"]},
 ("4_PurchaseOrders","status"): {"open":["open","released","outstanding","pending","not delivered"],"partial":["partial","partially received","part received","partially delivered"],"closed":["closed","complete","completed","received","delivered","fully received"],"cancelled":["cancelled","canceled","deleted","rejected"]},
 ("2_Consumption","transaction_type"): {"issue":["issue","goods issue","gi","consumption","requisition","maintenance issue"],"sale":["sale","sales","sales delivery","delivery","shipment","invoice","customer delivery"],"production_consumption":["production","production issue","production consumption","backflush","wip issue","manufacturing"],"transfer_out":["transfer","transfer out","stock transfer","transfer posting"],"scrap":["scrap","write off","waste"],"adjustment":["adjustment","adj","correction","cycle count","inventory difference"]},
 ("Item_Master","inventory_class"): {"raw_material":["raw","raw material","raw materials","rm"],"component":["component","components","part","semi finished"],"finished_good":["finished","finished good","finished goods","fg","product"],"trade_good":["trading good","trading goods","trade good","resale","merchandise"],"mro_spare":["spare","spare part","spare parts","mro","maintenance spare","maintenance"],"consumable":["consumable","consumables","supplies","operating supplies"],"perishable":["perishable","perishables","shelf life","chemical"],"wip":["wip","work in progress"]},
 ("Item_Master","tracking_mode"): {"batch":["batch","lot","batch managed","yes batch"],"serial":["serial","serialised","serialized"],"none":["none","no","not tracked","n"]},
 ("Item_Master","ownership"): {"own":["own","owned","company","standard"],"consignment":["consignment","vendor owned","supplier owned","vmi"],"customer_owned":["customer owned","customer","client owned"]},
 ("Nodes","layer"): {"supplier_t1":["supplier","vendor","supplier tier 1"],"plant":["plant","factory","mill","mine","works"],"dc":["dc","distribution centre","distribution center","warehouse","depot","hub"],"store":["store","branch","shop","outlet","retail"]},
 ("Nodes","operator_type"): {"own":["own","company","internal"],"third_party":["third party","3pl","external","contractor"],"vmi":["vmi","vendor managed"]},
 ("3_Replenishment","policy"): {"reorder_point":["reorder point","rop","reorder level"],"min_max":["min max","minmax","min/max"],"periodic_review":["periodic","periodic review","fixed interval"],"kanban":["kanban","two bin"],"mrp":["mrp","planned"]},
}

# ------------------------------------------------------------------ reading
def _clean_cols(df):
    df = df.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    df.columns = [str(c).strip() for c in df.columns]
    return df

def _promote_header(raw):
    raw = raw.dropna(how="all").dropna(axis=1, how="all").reset_index(drop=True)
    if raw.empty: return raw
    nn = raw.head(10).notna().sum(axis=1); r = int(next(i for i, v in nn.items() if v >= 0.8 * nn.max()))
    df = raw.iloc[r + 1:].reset_index(drop=True); df.columns = [str(c).strip() if pd.notna(c) else f"column_{i+1}" for i, c in enumerate(raw.iloc[r])]
    return _clean_cols(df)

def read_sources(files):
    """files: list of (filename, bytes). Returns {source name: DataFrame}. Finds the header row if the report has title rows above it."""
    out = {}
    for name, b in files:
        if name.lower().endswith(".csv"):
            raw = pd.read_csv(io.BytesIO(b), sep=None, engine="python", header=None, dtype=object, keep_default_na=False, na_values=[""]); out[name] = _promote_header(raw)
        else:
            for sh, raw in pd.read_excel(io.BytesIO(b), sheet_name=None, header=None, dtype=object, keep_default_na=False, na_values=[""]).items(): out[f"{name} / {sh}"] = _promote_header(raw)
    return out

# ------------------------------------------------------------------ suggestions
def _norm(s): return re.sub(r"[^a-z0-9]+", " ", str(s).lower()).strip()

def _score(col, field):
    c = _norm(col); ct = set(c.split()); best = 0.0
    for n in [_norm(field)] + [_norm(a) for a in ALIASES.get(field, [])]:
        if not n: continue
        nt = set(n.split())
        if c == n: return 1.0
        if nt <= ct and (len(nt) >= 2 or len(n) >= 4): best = max(best, 0.85)
        elif ct <= nt and (len(ct) >= 2 or len(c) >= 4): best = max(best, 0.7)
        best = max(best, 0.9 * difflib.SequenceMatcher(None, c, n).ratio() if difflib.SequenceMatcher(None, c, n).ratio() >= 0.8 else 0)
    return best

def suggest_columns(template, columns, min_score=0.6):
    """Returns {field: (column, score)} using each column at most once, best matches first."""
    pairs = sorted(((_score(c, f), f, c) for f, _, _ in SPEC[template] for c in columns), reverse=True)
    out, used = {}, set()
    for s, f, c in pairs:
        if s < min_score or f in out or c in used: continue
        out[f] = (c, round(s, 2)); used.add(c)
    return out

def coverage(template, columns):
    sug = suggest_columns(template, columns); req = [f for f, r, _ in SPEC[template] if r == "Y"]
    return sum(1 for f in req if f in sug) / len(req)

def detect_source(template, sources, min_cov=0.6):
    best = max(((coverage(template, list(df.columns)), n) for n, df in sources.items()), default=(0, None))
    return best[1] if best[0] >= min_cov else None

def suggest_values(template, field, raw_values):
    """Returns {raw value: standard value or None}."""
    allowed = ALLOWED.get((template, field), []); syn = VAL_SYN.get((template, field), {}); out = {}
    lookup = {_norm(a): a for a in allowed}
    for std, words in syn.items():
        for w in words: lookup.setdefault(_norm(w), std)
    for raw in raw_values:
        n = _norm(raw); hit = lookup.get(n)
        if hit is None and n:
            close = difflib.get_close_matches(n, list(lookup), n=1, cutoff=0.85); hit = lookup[close[0]] if close else None
        out[raw] = hit
    return out

# ------------------------------------------------------------------ building the workbook
def _to_num(s):
    if s.dtype == object: s = s.astype(str).str.replace(",", "", regex=False).str.replace(r"\s+", "", regex=True).replace({"nan": np.nan, "None": np.nan, "": np.nan})
    return pd.to_numeric(s, errors="coerce").where(lambda x: x.notna(), np.nan)

def guess_dayfirst(series):
    """True if the text dates must be day first, False if month first, None if every date is ambiguous (or not text)."""
    a = b = 0
    for v in series.dropna().astype(str).head(5000):
        m = re.match(r"^\s*(\d{1,2})[/.\-](\d{1,2})[/.\-](\d{2,4})", v)
        if m:
            a = max(a, int(m.group(1))); b = max(b, int(m.group(2)))
    if a > 12 and b <= 12: return True
    if b > 12 and a <= 12: return False
    return None

def apply_table(template, df, tmap):
    """tmap: {"fields": {field: {"col": c} or {"const": v}}, "values": {field: {raw: std}}, "dayfirst": bool}"""
    out = pd.DataFrame(index=df.index)
    for field, req, typ in SPEC[template]:
        m = tmap.get("fields", {}).get(field)
        if not m: continue
        s = df[m["col"]] if "col" in m and m["col"] in df.columns else pd.Series([m.get("const")] * len(df), index=df.index)
        if typ == "number":
            parsed = _to_num(s); s = parsed.where(parsed.notna() | s.isna(), s)
        elif typ == "date":
            with warnings.catch_warnings():
                warnings.simplefilter("ignore"); p = pd.to_datetime(s, errors="coerce", dayfirst=bool(tmap.get("dayfirst")))
            s = p.where(p.notna() | s.isna(), s)
        elif typ == "enum":
            vm = tmap.get("values", {}).get(field, {}); s = s.map(lambda v: vm.get(str(v), vm.get(v, v)) if pd.notna(v) else v)
            if field in ("criticality", "ved_class"): s = s.astype(object).where(s.isna(), s.astype(str).str.upper().str.strip())
        else:
            s = s.astype(object).where(s.isna(), s.astype(str).str.strip())
        out[field] = s
    return out

def build_workbook(sources, profile):
    dfs = {}
    for t in TEMPLATES:
        tm = profile.get("tables", {}).get(t)
        if tm and tm.get("source") in sources: dfs[t] = apply_table(t, sources[tm["source"]], tm)
    if "Item_Master" in dfs: dfs["Item_Master"] = dfs["Item_Master"].drop_duplicates("item_code").reset_index(drop=True)
    if "Nodes" in dfs: dfs["Nodes"] = dfs["Nodes"].drop_duplicates("node_id").reset_index(drop=True)
    if "Nodes" not in dfs:   # derive the location list from the other reports
        ids = pd.concat([dfs[t][c] for t, c in [("1_StockOnHand", "node_id"), ("2_Consumption", "node_id"), ("3_Replenishment", "node_id"), ("4_PurchaseOrders", "destination_node_id")] if t in dfs and c in dfs[t]], ignore_index=True).dropna().drop_duplicates() if dfs else pd.Series(dtype=object)
        dfs["Nodes"] = pd.DataFrame({"node_id": ids, "node_name": ids, "layer": "dc"}); dfs["_nodes_derived"] = True
    if "Links" not in dfs: dfs["Links"] = pd.DataFrame(columns=["from_node_id", "to_node_id", "lead_time_days"])
    return dfs

def to_xlsx_bytes(dfs):
    b = io.BytesIO()
    with pd.ExcelWriter(b, engine="openpyxl", datetime_format="yyyy-mm-dd", date_format="yyyy-mm-dd") as w:
        for t in TEMPLATES:
            if t in dfs: dfs[t].to_excel(w, sheet_name=t, index=False)
    return b.getvalue()

def profile_to_json(profile): return json.dumps(profile, indent=1, default=str)

# ------------------------------------------------------------------ the screen
def render_page(st, eng):
    st.title("Map my data")
    st.caption("Load your own reports, match their columns to the Module 1 layout, check them, then use them in the app. Synthetic or anonymised data only until approval is in place.")
    files = st.file_uploader("Reports (.xlsx or .csv, several files are fine)", type=["xlsx", "csv"], accept_multiple_files=True)
    pf = st.file_uploader("Optional: a saved mapping profile (.json) to reuse", type=["json"])
    if not files:
        st.info("Upload one or more reports to begin. A stock report and a consumption report are the minimum; location and lead-time lists are needed too, or can be made from your other reports.")
        return
    sources = read_sources([(f.name, f.getvalue()) for f in files])
    saved = json.loads(pf.getvalue()).get("tables", {}) if pf else {}
    st.write(f"Found {len(sources)} report tables: " + ", ".join(f"{n} ({len(d)} rows)" for n, d in sources.items()))
    profile = {"tables": {}}
    for t in TEMPLATES:
        names = ["(none)"] + list(sources)
        default = saved.get(t, {}).get("source") if saved.get(t, {}).get("source") in sources else detect_source(t, sources)
        with st.expander(f"{t}" + (" (optional: made automatically if left empty)" if t in ("Nodes", "Links") else ""), expanded=False):
            src = st.selectbox(f"Report table for {t}", names, index=names.index(default) if default in names else 0, key=f"{t}|src")
            if src == "(none)": continue
            df = sources[src]; cols = list(df.columns); sug = suggest_columns(t, cols); sv = saved.get(t, {}).get("fields", {})
            has_date = any(typ == "date" for _, _, typ in SPEC[t])
            dayfirst = False
            if has_date:
                guesses = [guess_dayfirst(df[sug[f][0]]) for f, _, typ in SPEC[t] if typ == "date" and f in sug]
                g = next((x for x in guesses if x is not None), None)
                if g is None and any(not str(c).startswith("_") for c in guesses): st.caption("Dates written as text could not be told apart (for example 05/06/2026). Tick the box if they are day first.")
                dayfirst = st.checkbox("Dates are day first (31/12/2026)", value=bool(g if g is not None else saved.get(t, {}).get("dayfirst", False)), key=f"{t}|df")
            tm = {"source": src, "dayfirst": dayfirst, "fields": {}, "values": {}}
            for field, req, typ in SPEC[t]:
                opts = ["(not mapped)", "(fixed value)"] + cols; pre = sv.get(field, {})
                if "col" in pre and pre["col"] in cols: idx = opts.index(pre["col"])
                elif "const" in pre: idx = 1
                elif field in sug: idx = opts.index(sug[field][0])
                else: idx = 0
                c1, c2 = st.columns([3, 2])
                pick = c1.selectbox(f"{field}{' *' if req == 'Y' else ''}" + (f"  (suggested, match {sug[field][1]})" if field in sug and idx == opts.index(sug[field][0]) else ""), opts, index=idx, key=f"{t}|{field}|col")
                if pick == "(fixed value)":
                    cv = c2.text_input("Value for every row", str(pre.get("const", "")), key=f"{t}|{field}|const"); tm["fields"][field] = {"const": cv}
                elif pick != "(not mapped)":
                    tm["fields"][field] = {"col": pick}
                    if typ == "enum" and (t, field) in ALLOWED:
                        raws = [str(v) for v in df[pick].dropna().unique()[:40]]; guess = suggest_values(t, field, raws); old = saved.get(t, {}).get("values", {}).get(field, {})
                        tbl = pd.DataFrame({"your_value": raws, "standard_value": [old.get(r) or guess.get(r) or "" for r in raws]})
                        ed = st.data_editor(tbl, key=f"{t}|{field}|vals", hide_index=True, column_config={"standard_value": st.column_config.SelectboxColumn("standard_value", options=[""] + ALLOWED[(t, field)])})
                        tm["values"][field] = {r: v for r, v in zip(ed.your_value, ed.standard_value) if v}
            profile["tables"][t] = tm
    st.divider()
    if st.button("Build and check"):
        dfs = build_workbook(sources, profile); derived = dfs.pop("_nodes_derived", False)
        data = {k: v for k, v in dfs.items()}; iss, score = eng.validate(data)
        st.session_state["map_result"] = dict(dfs=dfs, issues=iss, score=score, profile=profile, derived=derived, missing=[s for s in eng.REQ if s not in data])
    r = st.session_state.get("map_result") if "map_result" in st.session_state else None
    if r:
        st.subheader("Check result")
        c = st.columns(3); c[0].metric("Data-quality score", r["score"]); c[1].metric("Errors", int((r["issues"].severity == "error").sum()) if len(r["issues"]) else 0); c[2].metric("Warnings", int((r["issues"].severity == "warning").sum()) if len(r["issues"]) else 0)
        st.write("Rows built: " + ", ".join(f"{k} {len(v)}" for k, v in r["dfs"].items()))
        if r["derived"]: st.info("No Nodes table was mapped, so the location list was made from your other reports. Every location is set to type dc; map a Nodes table to say which are plants, stores and so on.")
        if r["missing"]: st.error("Still missing: " + ", ".join(r["missing"]) + ". Map them before using the data.")
        if len(r["issues"]): st.dataframe(r["issues"].head(200), hide_index=True)
        st.caption("Press Build and check again after you change any mapping.")
        xb = to_xlsx_bytes(r["dfs"])
        st.download_button("Download the mapped workbook (.xlsx)", xb, "scict_mapped_workbook.xlsx")
        st.download_button("Save this mapping (.json) to reuse next time", profile_to_json(r["profile"]).encode("utf-8"), "scict_mapping_profile.json")
        if not r["missing"] and st.button("Use this data in the app"):
            st.session_state["mapped_bytes"] = xb
            st.success("Done. In the sidebar, set Data to Mapped data, then open any view.")
