"""
SCICT Module 1 - Inventory Intelligence engine (prototype v0.1)
Steps: load -> validate (data-quality score) -> valuation -> ageing -> rotation (FIFO/FEFO) ->
classification (ABC-XYZ, demand pattern) -> risk (stockout, expiry, overstock, dead stock, parameters) -> alerts -> KPIs.
Every alert states the rule that raised it. Run: python scict_engine.py data.xlsx results.xlsx
"""
import pandas as pd, numpy as np, math, sys

CFG = dict(
    outflow=["issue", "sale", "production_consumption"],
    abc_cuts=(0.80, 0.95), xyz_cuts=(0.5, 1.0), sb_adi=1.32, sb_cv2=0.49,
    z={"A": 2.05, "B": 1.65, "C": 1.28},
    stockout_p=0.25, mc_runs=2000, spike_ratio=2.0, spike_ratio_erratic=4.0,
    overstock_days=365, overstock_days_perishable=180, target_cover_days=180, max_cover_days=240,
    dead_days=270, expiry_horizon=180, rop_tolerance=0.6,
    age_buckets=[0, 30, 60, 90, 180, 365, 10**6], age_labels=["0-30", "31-60", "61-90", "91-180", "181-365", "365+"],
    provision=[(90, 0.0), (180, 0.10), (270, 0.30), (365, 0.60), (10**6, 1.0)],   # by days since last movement
)
CLASSES = "raw_material component wip finished_good trade_good mro_spare consumable perishable regulated returnable consignment returns project_stock".split()
REQ = {
 "Item_Master": ["item_code", "description", "inventory_class", "uom", "unit_cost", "tracking_mode", "ownership"],
 "Nodes": ["node_id", "node_name", "layer"], "Links": ["from_node_id", "to_node_id", "lead_time_days"],
 "1_StockOnHand": ["snapshot_date", "node_id", "item_code", "status", "quantity", "uom", "unit_cost"],
 "2_Consumption": ["transaction_date", "node_id", "item_code", "transaction_type", "quantity"],
 "3_Replenishment": ["node_id", "item_code", "lead_time_days"],
 "4_PurchaseOrders": ["po_number", "po_line", "supplier_id", "item_code", "destination_node_id", "order_date", "due_date", "ordered_qty", "status"],
}
ENUM = {
 ("Item_Master", "inventory_class"): CLASSES, ("Item_Master", "tracking_mode"): ["none", "batch", "serial"],
 ("Item_Master", "ownership"): ["own", "consignment", "customer_owned"],
 ("1_StockOnHand", "status"): ["available", "blocked", "quarantine", "in_transit", "reserved"],
 ("2_Consumption", "transaction_type"): ["issue", "sale", "production_consumption", "transfer_out", "scrap", "adjustment"],
 ("4_PurchaseOrders", "status"): ["open", "partial", "closed", "cancelled"],
}
NUMC = {"Item_Master": ["unit_cost"], "1_StockOnHand": ["quantity", "unit_cost"], "2_Consumption": ["quantity"],
        "3_Replenishment": ["lead_time_days"], "4_PurchaseOrders": ["ordered_qty", "received_qty", "unit_price"], "Links": ["lead_time_days"]}
DATEC = {"1_StockOnHand": ["snapshot_date", "receipt_date", "manufacture_date", "expiry_date"], "2_Consumption": ["transaction_date"],
         "4_PurchaseOrders": ["order_date", "due_date", "last_receipt_date"]}

# ------------------------------------------------------------------ load + validate
def load(path):
    data = pd.read_excel(path, sheet_name=None)
    return {k: v for k, v in data.items() if k in REQ}

def validate(data):
    iss = []
    def add(sheet, row, field, sev, msg): iss.append(dict(sheet=sheet, row=row, field=field, severity=sev, issue=msg))
    nrows = 0
    for sh, req in REQ.items():
        if sh not in data: add(sh, None, None, "error", "sheet missing"); continue
        df = data[sh]; nrows += len(df)
        for f in req:
            if f not in df.columns: add(sh, None, f, "error", "required column missing")
        for f in req:
            if f in df.columns:
                for i in df.index[df[f].isna()]: add(sh, i + 2, f, "error", "required value is empty")
        for f in NUMC.get(sh, []):
            if f in df.columns:
                num = pd.to_numeric(df[f], errors="coerce")
                for i in df.index[df[f].notna() & num.isna()]: add(sh, i + 2, f, "error", "not a number")
                for i in df.index[num < 0]: add(sh, i + 2, f, "error", "negative value")
                if f in ("quantity", "ordered_qty"):
                    for i in df.index[num == 0]: add(sh, i + 2, f, "warning", "zero quantity")
        for f in DATEC.get(sh, []):
            if f in df.columns:
                d = pd.to_datetime(df[f], errors="coerce")
                for i in df.index[df[f].notna() & d.isna()]: add(sh, i + 2, f, "error", "not a valid date")
        for (s2, f), allowed in ENUM.items():
            if s2 == sh and f in df.columns:
                for i in df.index[df[f].notna() & ~df[f].isin(allowed)]: add(sh, i + 2, f, "error", f"value not allowed ({df.at[i, f]})")
    if all(s in data for s in REQ):
        im, nd, so, co, rp, po = (data[k] for k in ["Item_Master", "Nodes", "1_StockOnHand", "2_Consumption", "3_Replenishment", "4_PurchaseOrders"])
        items, nodes = set(im.item_code.dropna()), set(nd.node_id.dropna())
        for i in im.index[im.item_code.duplicated(keep=False) & im.item_code.notna()]: add("Item_Master", i + 2, "item_code", "error", "duplicate item code")
        for sh, df, cols in [("1_StockOnHand", so, ["item_code"]), ("2_Consumption", co, ["item_code"]), ("3_Replenishment", rp, ["item_code"]), ("4_PurchaseOrders", po, ["item_code"])]:
            for i in df.index[df.item_code.notna() & ~df.item_code.isin(items)]: add(sh, i + 2, "item_code", "error", "item not in Item_Master")
        for sh, df, c in [("1_StockOnHand", so, "node_id"), ("2_Consumption", co, "node_id"), ("3_Replenishment", rp, "node_id"), ("4_PurchaseOrders", po, "destination_node_id")]:
            for i in df.index[df[c].notna() & ~df[c].isin(nodes)]: add(sh, i + 2, c, "error", "location not in Nodes")
        for i in po.index[po.duplicated(["po_number", "po_line"], keep=False)]: add("4_PurchaseOrders", i + 2, "po_number", "error", "duplicate PO line")
        for i in po.index[po.supplier_id.notna() & ~po.supplier_id.isin(nodes)]: add("4_PurchaseOrders", i + 2, "supplier_id", "warning", "supplier not in Nodes")
        sd = so.copy()
        for c in DATEC["1_StockOnHand"]: sd[c] = pd.to_datetime(sd[c], errors="coerce")
        snap = sd.snapshot_date.max()
        for i in sd.index[sd.receipt_date > snap]: add("1_StockOnHand", i + 2, "receipt_date", "error", "receipt date after snapshot date")
        for i in sd.index[sd.expiry_date < sd.manufacture_date]: add("1_StockOnHand", i + 2, "expiry_date", "error", "expiry before manufacture date")
        for i in sd.index[sd.expiry_date < sd.receipt_date]: add("1_StockOnHand", i + 2, "expiry_date", "error", "expiry before receipt date")
        m = so.merge(im[["item_code", "uom", "tracking_mode", "inventory_class"]], on="item_code", how="left", suffixes=("", "_m"))
        for i in m.index[m.uom_m.notna() & (m.uom != m.uom_m)]: add("1_StockOnHand", i + 2, "uom", "warning", "unit of measure differs from Item_Master")
        for i in m.index[(m.tracking_mode == "batch") & m.batch_lot.isna() & (m.status != "in_transit")]: add("1_StockOnHand", i + 2, "batch_lot", "warning", "batch-tracked item has no batch_lot")
        for i in m.index[(m.inventory_class == "perishable") & m.expiry_date.isna() & (m.status != "in_transit")]: add("1_StockOnHand", i + 2, "expiry_date", "warning", "perishable item has no expiry date")
        for i in so.index[so.duplicated(["node_id", "item_code", "batch_lot", "status", "receipt_date"], keep=False) & so.batch_lot.notna()]: add("1_StockOnHand", i + 2, "batch_lot", "warning", "duplicate stock row for the same lot")
        pdd = po.copy()
        for c in DATEC["4_PurchaseOrders"]: pdd[c] = pd.to_datetime(pdd[c], errors="coerce")
        for i in pdd.index[pdd.due_date < pdd.order_date]: add("4_PurchaseOrders", i + 2, "due_date", "error", "due date before order date")
        cd = pd.to_datetime(co.transaction_date, errors="coerce")
        for i in co.index[cd > snap]: add("2_Consumption", i + 2, "transaction_date", "warning", "transaction after snapshot date")
    iss = pd.DataFrame(iss, columns=["sheet", "row", "field", "severity", "issue"])
    rows_err = iss[iss.severity == "error"].drop_duplicates(["sheet", "row"]).shape[0]
    rows_warn = iss[iss.severity == "warning"].drop_duplicates(["sheet", "row"]).shape[0]
    score = max(0.0, 100 * (1 - (rows_err + 0.3 * rows_warn) / max(nrows, 1)))
    return iss, round(score, 1)

# ------------------------------------------------------------------ engine
OPTIONAL = {
 "Item_Master": ["criticality", "ved_class", "category", "shelf_life_days", "primary_supplier_id"],
 "1_StockOnHand": ["batch_lot", "receipt_date", "manufacture_date", "expiry_date"],
 "2_Consumption": ["batch_lot"],
 "3_Replenishment": ["reorder_point", "max_qty", "safety_stock"],
 "4_PurchaseOrders": ["received_qty", "unit_price", "last_receipt_date"],
}
def prep(data, cfg):
    d = {k: v.copy() for k, v in data.items()}
    for sh, cols in OPTIONAL.items():
        for c in cols:
            if c not in d[sh]: d[sh][c] = np.nan
    for sh, cols in DATEC.items():
        for c in cols:
            if c in d[sh]: d[sh][c] = pd.to_datetime(d[sh][c], errors="coerce")
    for sh, cols in NUMC.items():
        for c in cols:
            if c in d[sh]: d[sh][c] = pd.to_numeric(d[sh][c], errors="coerce")
    return d

def run(data, cfg=CFG, seed=7):
    rng = np.random.default_rng(seed)
    d = prep(data, cfg)
    im, so, co, rp, po = d["Item_Master"], d["1_StockOnHand"], d["2_Consumption"], d["3_Replenishment"], d["4_PurchaseOrders"]
    snap = so.snapshot_date.max(); imx = im.set_index("item_code")
    out = {}
    so = so.merge(im[["item_code", "inventory_class", "ownership", "criticality", "ved_class"]], on="item_code", how="left")
    so["value"] = so.quantity * so.unit_cost
    so["value_group"] = np.select([so.ownership == "consignment", so.status == "in_transit", so.status.isin(["quarantine", "blocked"])],
                                  ["consignment (not owned)", "in transit", "held (quarantine/blocked)"], "owned usable")
    out["valuation"] = so.pivot_table(index="inventory_class", columns="value_group", values="value", aggfunc="sum", fill_value=0, margins=True, margins_name="Total").round(0).reset_index()
    # ---- demand
    cons = co[co.transaction_type.isin(cfg["outflow"])].copy()
    days90 = pd.date_range(snap - pd.Timedelta(days=89), snap)
    dem = cons.groupby(["item_code", "node_id", "transaction_date"]).quantity.sum().unstack("transaction_date", fill_value=0)
    dem = dem.reindex(columns=days90, fill_value=0)
    first_day = cons.transaction_date.min()
    last_move = cons.groupby(["item_code", "node_id"]).transaction_date.max()
    stats = pd.DataFrame({"d90": dem.mean(axis=1), "sd90": dem.std(axis=1, ddof=0), "d21": dem.iloc[:, -21:].mean(axis=1), "prev69": dem.iloc[:, :-21].mean(axis=1)})
    stats["spike_ratio"] = stats.d21 / stats.prev69.replace(0, np.nan)
    # ---- classification (item level, all nodes)
    cons["val"] = cons.quantity * cons.item_code.map(imx.unit_cost)
    av = cons.groupby("item_code").val.sum().reindex(im.item_code).fillna(0).sort_values(ascending=False)
    cum = av.cumsum() / av.sum()
    abc = pd.Series(np.where(av <= 0, "C", np.where(cum - av / av.sum() < cfg["abc_cuts"][0], "A", np.where(cum - av / av.sum() < cfg["abc_cuts"][1], "B", "C"))), index=av.index)
    mo = cons.assign(m=cons.transaction_date.dt.to_period("M")).groupby(["item_code", "m"]).quantity.sum().unstack(fill_value=0)
    full = [c for c in mo.columns if c.start_time >= first_day.to_period("M").start_time + pd.offsets.MonthBegin(1) and c.end_time <= snap]
    mo = mo[full].reindex(im.item_code, fill_value=0)
    cv = mo.std(axis=1, ddof=0) / mo.mean(axis=1).replace(0, np.nan)
    xyz = pd.Series(np.where(cv.isna(), "Z", np.where(cv < cfg["xyz_cuts"][0], "X", np.where(cv <= cfg["xyz_cuts"][1], "Y", "Z"))), index=cv.index)
    wk = cons.assign(w=cons.transaction_date.dt.to_period("W")).groupby(["item_code", "w"]).quantity.sum().unstack(fill_value=0).reindex(im.item_code, fill_value=0)
    nz = (wk > 0).sum(axis=1); adi = wk.shape[1] / nz.replace(0, np.nan)
    cv2 = (wk.where(wk > 0).std(axis=1, ddof=0) / wk.where(wk > 0).mean(axis=1)) ** 2
    pat = np.where(nz == 0, "no demand", np.where((adi < cfg["sb_adi"]) & (cv2 < cfg["sb_cv2"]), "smooth", np.where(adi >= cfg["sb_adi"], np.where(cv2 < cfg["sb_cv2"], "intermittent", "lumpy"), "erratic")))
    cls = pd.DataFrame({"annual_value": av.round(0), "abc": abc, "xyz": xyz.reindex(abc.index), "cv_monthly": cv.reindex(abc.index).round(2), "demand_pattern": pd.Series(pat, index=wk.index).reindex(abc.index)})
    cls["cell"] = cls.abc + cls.xyz; cls = cls.join(im.set_index("item_code")[["description", "inventory_class"]]).reset_index().rename(columns={"index": "item_code"})
    out["classification"] = cls
    out["abc_xyz_matrix"] = pd.crosstab(cls.abc, cls.xyz).reset_index()
    # ---- ageing
    st = so[so.status != "in_transit"].copy()
    st["age_days"] = (snap - st.receipt_date).dt.days
    st["age_bucket"] = pd.cut(st.age_days, cfg["age_buckets"], labels=cfg["age_labels"], right=True, include_lowest=True).astype(object).fillna("unknown")
    out["ageing_by_bucket"] = st[st.value_group == "owned usable"].pivot_table(index="inventory_class", columns="age_bucket", values="value", aggfunc="sum", fill_value=0).round(0).reset_index()
    out["wtd_avg_age_days"] = round(float(np.average(st.age_days.fillna(0), weights=st.value.clip(lower=1))), 1)
    # ---- rotation (FIFO / FEFO)
    avail = so[(so.status == "available") & (so.quantity > 0) & so.batch_lot.notna()]
    cb = cons[cons.batch_lot.notna()]
    rot = []
    for (item, node), g in cb.groupby(["item_code", "node_id"]):
        L = avail[(avail.item_code == item) & (avail.node_id == node)]
        if L.empty: continue
        fefo = L.expiry_date.notna().any()
        li = L.groupby("batch_lot").agg(rd=("receipt_date", "min"), exp=("expiry_date", "min"))
        n = chk = 0; ex = None
        for t in g.itertuples():
            if t.batch_lot not in li.index: continue
            chk += 1; me = li.loc[t.batch_lot]
            oth = li[(li.index != t.batch_lot) & (li.rd <= t.transaction_date) & ((li.exp >= t.transaction_date) | li.exp.isna())]
            bad = oth[oth.exp < me.exp] if fefo else oth[oth.rd < me.rd]
            if len(bad):
                n += 1
                if ex is None: ex = (t.batch_lot, bad.index[0], me.exp if fefo else me.rd, bad.iloc[0].exp if fefo else bad.iloc[0].rd)
        if n: rot.append(dict(item_code=item, node_id=node, rule="FEFO" if fefo else "FIFO", breaches=n, issues_checked=chk, example=ex))
    rot = pd.DataFrame(rot, columns=["item_code", "node_id", "rule", "breaches", "issues_checked", "example"]); out["rotation_breaches"] = rot
    # ---- cover, open supply and Monte Carlo stockout risk
    a = so[so.status == "available"].groupby(["item_code", "node_id"]).agg(avail=("quantity", "sum"), unit_cost=("unit_cost", "mean"))
    r = rp.set_index(["item_code", "node_id"])
    opn = po[po.status.isin(["open", "partial"])].assign(rem=lambda x: x.ordered_qty - x.received_qty.fillna(0))
    opn = opn[opn.rem > 0].groupby(["item_code", "destination_node_id"]).agg(po_qty=("rem", "sum"), po_due=("due_date", "min"), po_supplier=("supplier_id", "first"), po_number=("po_number", "first"))
    opn.index.names = ["item_code", "node_id"]
    cov = a.join(stats, how="left").join(r[["lead_time_days", "reorder_point", "max_qty", "safety_stock"]], how="left").join(opn, how="left")
    cov = cov.join(imx[["inventory_class", "criticality", "ved_class", "description"]], on="item_code")
    cov["d_use"] = cov.d90.fillna(0)
    cov["cover_days"] = cov.avail / cov.d_use.replace(0, np.nan)
    cov["cover_days_recent"] = cov.avail / cov.d21.replace(0, np.nan)
    cov["po_overdue"] = cov.po_due < snap
    H = np.where(cov.po_due.notna() & ~cov.po_overdue, (cov.po_due - snap).dt.days.clip(lower=1), cov.lead_time_days.fillna(14))
    cov["horizon_days"] = H
    pst, sf = [], []
    for (item, node), row in cov.iterrows():
        arr = dem.loc[(item, node)].values if (item, node) in dem.index else np.zeros(90)
        if arr.sum() == 0: pst.append(0.0); sf.append(0.0); continue
        s = rng.choice(arr, size=(cfg["mc_runs"], int(row.horizon_days))).sum(axis=1)
        pst.append(float((s > row.avail).mean())); sf.append(float(np.clip(s - row.avail, 0, None).mean()))
    cov["p_stockout"] = pst; cov["exp_shortfall_units"] = sf; cov["value_at_risk"] = cov.exp_shortfall_units * cov.unit_cost
    cov["days_since_move"] = [(snap - last_move.get(k, first_day - pd.Timedelta(days=1))).days for k in cov.index]
    out["cover"] = cov.reset_index()
    # ---- expiry risk by lot (FEFO order)
    ex_rows = []
    sx = so[(so.status.isin(["available", "reserved"])) & so.expiry_date.notna() & (so.quantity > 0)].sort_values(["item_code", "node_id", "expiry_date"])
    for (item, node), g in sx.groupby(["item_code", "node_id"]):
        d90v = float(stats.d90.get((item, node), 0)); cumq = 0
        for t in g.itertuples():
            dte = (t.expiry_date - snap).days
            cap = d90v * max(dte, 0); expq = float(np.clip(cumq + t.quantity - cap, 0, t.quantity)); cumq += t.quantity
            if dte < 0 and t.status == "available": ex_rows.append(dict(item_code=item, node_id=node, lot=t.batch_lot, kind="expired", days_to_expiry=dte, qty=t.quantity, expiring_qty=t.quantity, value=t.quantity * t.unit_cost))
            elif dte >= 0 and expq >= 1 and dte <= cfg["expiry_horizon"]: ex_rows.append(dict(item_code=item, node_id=node, lot=t.batch_lot, kind="at_risk", days_to_expiry=dte, qty=t.quantity, expiring_qty=round(expq), value=round(expq) * t.unit_cost))
    expiry = pd.DataFrame(ex_rows, columns=["item_code", "node_id", "lot", "kind", "days_to_expiry", "qty", "expiring_qty", "value"]); out["expiry_risk"] = expiry
    # ---- dead stock provisioning
    cv_ = cov[(cov.avail > 0)].copy()
    cv_["prov_pct"] = [next(p for lim, p in cfg["provision"] if ds <= lim) for ds in cv_.days_since_move]
    cv_["stock_value"] = cv_.avail * cv_.unit_cost; cv_["provision"] = cv_.stock_value * cv_.prov_pct
    own = set(im.item_code[im.ownership == "own"]); cv_ = cv_[cv_.index.get_level_values(0).isin(own)]
    out["provision"] = cv_.reset_index()[["item_code", "node_id", "description", "inventory_class", "avail", "stock_value", "days_since_move", "prov_pct", "provision"]].round(2)
    # ---- alerts
    AL = []
    pat_map = cls.set_index("item_code").demand_pattern
    fmt = lambda v: "n/a" if pd.isna(v) else f"{v:.1f}"
    lvl = ["low", "medium", "high", "critical"]
    def sev(i, crit=None, ved=None): return lvl[min(3, max(0, i + (1 if (crit == "A" or ved == "V") else 0)))]
    def A(typ, item, node, severity, value, why, action, owner): AL.append(dict(type=typ, severity=severity, item_code=item, node_id=node, value_at_risk=round(float(value or 0), 0), why=why, recommended_action=action, owner=owner))
    for (item, node), x in cov.iterrows():
        if x.d_use > 0 and x.p_stockout >= cfg["stockout_p"]:
            base = 3 if x.p_stockout >= .8 else 2 if x.p_stockout >= .5 else 1
            po_txt = (f"open PO {x.po_number} from {x.po_supplier} is overdue (due {x.po_due:%Y-%m-%d})" if x.po_overdue else f"next supply arrives in {int(x.horizon_days)} days (PO {x.po_number})" if pd.notna(x.po_due) else f"no open PO; assumed replenishment in {int(x.horizon_days)} days (lead time)")
            A("stockout_risk", item, node, sev(base - 1, x.criticality, x.ved_class), x.value_at_risk,
              f"Monte Carlo (bootstrap of last 90 days): {x.p_stockout:.0%} chance of running out before supply; cover {x.cover_days:.1f} days ({fmt(x.cover_days_recent)} at last-21-day rate); {po_txt}",
              "Expedite or chase the open PO, transfer stock from another location, or place a new order", "Planning / Procurement")
        thr = cfg["spike_ratio_erratic"] if pat_map.get(item) in ("intermittent", "lumpy", "erratic") else cfg["spike_ratio"]
        if pd.notna(x.spike_ratio) and x.spike_ratio >= thr and x.d21 * 21 >= 5:
            A("demand_spike", item, node, sev(1, x.criticality), x.d21 * 21 * x.unit_cost, f"Demand over the last 21 days is {x.spike_ratio:.1f}x the previous 69 days", "Check whether the spike is real, then review reorder level and open orders", "Planning")
        lim = cfg["overstock_days_perishable"] if x.inventory_class == "perishable" else cfg["overstock_days"]
        if x.d_use > 0 and x.cover_days > lim:
            exq = x.avail - cfg["target_cover_days"] * x.d_use
            A("overstock", item, node, sev(1 if exq * x.unit_cost > 50000 else 0, x.criticality), exq * x.unit_cost, f"Cover is {x.cover_days:.0f} days against a limit of {lim}; excess over {cfg['target_cover_days']} days is {exq:.0f} units",
              "Stop reordering, transfer or promote, review max level", "Planning / Finance")
        if x.days_since_move >= cfg["dead_days"] and x.avail > 0:
            A("dead_stock", item, node, sev(2 if x.avail * x.unit_cost > 50000 else 1), x.avail * x.unit_cost, f"No issues or sales for {x.days_since_move} days; {x.avail:.0f} units on hand",
              "Review for return, transfer, sale or write-off; apply provision", "Finance / Planning")
        if pd.notna(x.reorder_point) and x.lead_time_days and x.d_use > 0:
            req = x.d_use * x.lead_time_days + cfg["z"].get(x.criticality, 1.65) * x.sd90 * math.sqrt(x.lead_time_days)
            if req >= 3 and x.reorder_point < cfg["rop_tolerance"] * req:
                A("reorder_point_low", item, node, sev(1, x.criticality), 0, f"Reorder point {x.reorder_point:.0f} is below {cfg['rop_tolerance']:.0%} of the {req:.0f} units needed to cover demand during the {int(x.lead_time_days)}-day lead time",
                  "Recalculate reorder point and safety stock", "Planning")
        if pd.notna(x.max_qty) and x.d_use > 0 and x.max_qty > cfg["max_cover_days"] * x.d_use:
            A("max_level_high", item, node, sev(1, x.criticality), (x.max_qty - cfg["target_cover_days"] * x.d_use) * x.unit_cost, f"Max level {x.max_qty:.0f} equals {x.max_qty/x.d_use:.0f} days of demand (limit {cfg['max_cover_days']})", "Reduce max level to match demand", "Planning")
    for t in expiry.itertuples():
        if t.kind == "expired": A("expired_stock", t.item_code, t.node_id, "critical", t.value, f"Lot {t.lot} expired {-t.days_to_expiry} days ago but is still available ({t.qty:.0f} units)", "Block the lot, quarantine and dispose; investigate how it stayed available", "Warehouse / Quality")
        else: A("expiry_risk", t.item_code, t.node_id, sev(2 if t.days_to_expiry <= 30 else 1), t.value, f"Lot {t.lot} expires in {t.days_to_expiry} days; at the last-90-day rate about {t.expiring_qty:.0f} of {t.qty:.0f} units will not be used in time (FEFO order)", "Prioritise issue, discount, transfer to a faster-moving location, or return to supplier", "Warehouse / Sales")
    for t in rot.itertuples():
        e = t.example; A("rotation_breach", t.item_code, t.node_id, sev(2 if t.breaches / max(t.issues_checked, 1) >= .5 else 1 if t.breaches / max(t.issues_checked, 1) >= .1 else 0), 0, f"{t.rule} rule broken on {t.breaches} of {t.issues_checked} checked issues; e.g. lot {e[0]} issued while earlier lot {e[1]} ({e[2]:%Y-%m-%d} vs {e[3]:%Y-%m-%d}) was in stock", "Enforce rotation at pick; review picking instructions", "Warehouse / Quality")
    for t in so[so.status.isin(["quarantine", "blocked"])].itertuples():
        age = (snap - t.receipt_date).days if pd.notna(t.receipt_date) else None
        A("held_stock", t.item_code, t.node_id, sev(1 if (age or 0) > 60 else 0), t.value, f"{t.quantity:.0f} units in {t.status} status, lot {t.batch_lot}, received {age} days ago", "Complete inspection and release, return or scrap", "Quality")
    for t in so[(so.ownership == "consignment") & (so.status != "in_transit")].itertuples():
        A("consignment_stock", t.item_code, t.node_id, "low", t.value, "Supplier-owned stock held on site; excluded from owned inventory value", "Keep out of valuation; settle on consumption", "Finance")
    for t in so[so.status == "in_transit"].itertuples():
        due = opn.po_due.get((t.item_code, t.node_id)); A("in_transit", t.item_code, t.node_id, "low", t.value, f"{t.quantity:.0f} units in transit; PO due {due:%Y-%m-%d}" if pd.notna(due) else f"{t.quantity:.0f} units in transit", "Track shipment to arrival", "Logistics / Planning")
    for t in po[(po.status.isin(["open", "partial"])) & (po.due_date < snap)].itertuples():
        A("overdue_po", t.item_code, t.destination_node_id, sev(1 if (snap - t.due_date).days > 7 else 0), (t.ordered_qty - (t.received_qty or 0)) * (t.unit_price or 0), f"PO {t.po_number} line {t.po_line} from {t.supplier_id} is {(snap - t.due_date).days} days overdue", "Chase supplier for a firm date", "Procurement")
    al = pd.DataFrame(AL); al["rank"] = al.severity.map({s: i for i, s in enumerate(lvl)})
    al = al.sort_values(["rank", "value_at_risk"], ascending=[False, False]).drop(columns="rank").reset_index(drop=True)
    al.insert(0, "alert_id", [f"AL-{i+1:04d}" for i in range(len(al))]); out["alerts"] = al
    # ---- KPIs
    owned = so[so.value_group == "owned usable"].value.sum()
    ann = av.sum(); dio = owned / (ann / 365) if ann else np.nan
    dead_v = al[al.type == "dead_stock"].value_at_risk.sum(); over_v = al[al.type == "overstock"].value_at_risk.sum(); exp_v = al[al.type.isin(["expired_stock", "expiry_risk"])].value_at_risk.sum()
    out["kpis"] = pd.DataFrame([
        ("Snapshot date", f"{snap:%Y-%m-%d}"), ("Owned usable inventory value", round(owned)), ("Held (quarantine/blocked) value", round(so[so.value_group.str.startswith("held")].value.sum())),
        ("In-transit value", round(so[so.value_group == "in transit"].value.sum())), ("Consignment value (not owned)", round(so[so.value_group.str.startswith("consignment")].value.sum())),
        ("Days inventory outstanding (DIO)", round(dio, 1)), ("Inventory turns per year", round(365 / dio, 2)), ("Weighted average age of stock (days)", out["wtd_avg_age_days"]),
        ("Dead stock value", round(dead_v)), ("Overstock excess value", round(over_v)), ("Expired or expiring value", round(exp_v)),
        ("Excess and obsolete as % of owned value", round(100 * (dead_v + over_v + exp_v) / owned, 1)),
        ("Provision required (ageing matrix)", round(out["provision"].provision.sum())),
        ("Items at stockout risk (alerts)", int((al.type == "stockout_risk").sum())), ("Critical alerts", int((al.severity == "critical").sum())), ("High alerts", int((al.severity == "high").sum())), ("Total alerts", len(al))],
        columns=["kpi", "value"])
    return out

KEYMAP = {"stockout_late_supplier": "stockout_risk", "stockout_import": "stockout_risk", "stockout_domestic": "stockout_risk", "demand_spike": "demand_spike", "overstock": "overstock",
          "dead_stock": "dead_stock", "near_expiry": "expiry_risk", "expired_available": "expired_stock", "fefo_breach": "rotation_breach", "quarantine_aged": "held_stock",
          "blocked_stock": "held_stock", "consignment_stock": "consignment_stock", "in_transit": "in_transit", "param_low_rop": "reorder_point_low", "param_high_max": "max_level_high"}
def score_against_key(alerts, key):
    rows = []
    got = set(zip(alerts.type, alerts.item_code, alerts.node_id))
    for pt, grp in key.groupby("problem_type"):
        t = KEYMAP[pt]; hit = sum((t, r.item_code, r.node_id) in got for r in grp.itertuples())
        rows.append(dict(problem_type=pt, planted=len(grp), detected=hit, detection_rate=f"{hit/len(grp):.0%}"))
    res = pd.DataFrame(rows)
    keyset = set(zip(key.problem_type.map(KEYMAP), key.item_code, key.node_id))
    spike_items = set(key[key.problem_type == "demand_spike"].item_code)
    extra = alerts[alerts.type.isin(set(KEYMAP.values()))].copy(); extra["planted"] = [((t, i, n) in keyset) or (t == "stockout_risk" and i in spike_items) for t, i, n in zip(extra.type, extra.item_code, extra.node_id)]
    ex = extra[~extra.planted].groupby("type").size().rename("other_alerts").reset_index()
    return res, ex

if __name__ == "__main__":
    src = sys.argv[1] if len(sys.argv) > 1 else "SCICT_Module1_Synthetic_Data.xlsx"
    dst = sys.argv[2] if len(sys.argv) > 2 else "SCICT_Module1_Results.xlsx"
    data = load(src); iss, score = validate(data); print("Data-quality score:", score, "| issues:", len(iss))
    res = run(data)
    key = pd.read_excel(src, sheet_name="Answer_Key"); det, extra = score_against_key(res["alerts"], key)
    print(det.to_string(index=False)); print("\nOther alerts of the same types (not planted):"); print(extra.to_string(index=False))
    with pd.ExcelWriter(dst, engine="openpyxl", datetime_format="yyyy-mm-dd") as w:
        res["kpis"].to_excel(w, sheet_name="KPIs", index=False); res["alerts"].to_excel(w, sheet_name="Alerts", index=False)
        pd.DataFrame([("Data-quality score", score)], columns=["metric", "value"]).to_excel(w, sheet_name="Data_Quality", index=False)
        iss.to_excel(w, sheet_name="Data_Quality", index=False, startrow=3)
        res["classification"].to_excel(w, sheet_name="ABC_XYZ", index=False); res["abc_xyz_matrix"].to_excel(w, sheet_name="ABC_XYZ_Matrix", index=False)
        res["valuation"].to_excel(w, sheet_name="Valuation", index=False); res["ageing_by_bucket"].to_excel(w, sheet_name="Ageing", index=False)
        res["provision"].to_excel(w, sheet_name="Provision", index=False); res["rotation_breaches"].astype(str).to_excel(w, sheet_name="Rotation", index=False)
        res["expiry_risk"].to_excel(w, sheet_name="Expiry_Risk", index=False)
        det.to_excel(w, sheet_name="Test_vs_AnswerKey", index=False); extra.to_excel(w, sheet_name="Test_vs_AnswerKey", index=False, startrow=len(det) + 3)
    print("written", dst)
