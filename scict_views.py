"""Pure-pandas helpers for the SCICT prototype screens (no Streamlit imports, so they can be tested on their own)."""
import pandas as pd, numpy as np

SEV = ["critical", "high", "medium", "low"]
INFO_TYPES = {"consignment_stock", "in_transit"}
TYPE_LABEL = {
    "stockout_risk": "Stockout risk", "demand_spike": "Demand spike", "overstock": "Overstock", "dead_stock": "Dead stock",
    "expiry_risk": "Expiry risk", "expired_stock": "Expired stock", "rotation_breach": "FIFO/FEFO breach", "held_stock": "Held stock",
    "reorder_point_low": "Reorder point too low", "max_level_high": "Max level too high", "overdue_po": "Overdue PO",
    "consignment_stock": "Consignment stock", "in_transit": "In transit",
}
STATUSES = ["new", "acknowledged", "in progress", "resolved", "snoozed"]

def kpi_dict(res):
    return dict(zip(res["kpis"].kpi, res["kpis"].value))

def money(v):
    try: return f"{float(v):,.0f}"
    except Exception: return str(v)

def add_keys(alerts):
    a = alerts.copy()
    a["alert_key"] = a.type + "|" + a.item_code.astype(str) + "|" + a.node_id.astype(str)
    a["type_label"] = a.type.map(TYPE_LABEL).fillna(a.type)
    return a

def health_score(alerts):
    """Transparent placeholder: 100 minus 5 per critical, 1 per high, 0.25 per medium alert (floor 0)."""
    n = alerts[~alerts.type.isin(INFO_TYPES)].severity.value_counts()
    return float(max(0.0, 100 - 5 * n.get("critical", 0) - 1 * n.get("high", 0) - 0.25 * n.get("medium", 0)))

def top_risks(alerts, n=10):
    a = add_keys(alerts[~alerts.type.isin(INFO_TYPES)])
    a["_r"] = a.severity.map({s: i for i, s in enumerate(SEV)})
    return a.sort_values(["_r", "value_at_risk"], ascending=[True, False]).head(n)[["alert_id", "severity", "type_label", "item_code", "description", "node_id", "value_at_risk", "why"]]

SEV_COLORS = {"critical": "#d62728", "high": "#ff7f0e", "medium": "#f2c200", "low": "#9e9e9e"}

def alerts_by_type(alerts):
    a = add_keys(alerts[~alerts.type.isin(INFO_TYPES)])
    t = a.pivot_table(index="type_label", columns="severity", values="alert_id", aggfunc="count", fill_value=0)
    return t.reindex(columns=[s for s in SEV if s in t.columns], fill_value=0)

def value_by_type(alerts):
    a = add_keys(alerts[~alerts.type.isin(INFO_TYPES)])
    return a.groupby("type_label").value_at_risk.sum().sort_values(ascending=False)

def stockout_table(res, nodes=None, classes=None, min_p=0.0):
    c = res["cover"]; c = c[c.d_use > 0].copy()
    if nodes: c = c[c.node_id.isin(nodes)]
    if classes: c = c[c.inventory_class.isin(classes)]
    c = c[c.p_stockout >= min_p].sort_values(["p_stockout", "value_at_risk"], ascending=False)
    c["po_status"] = np.where(c.po_due.isna(), "no open PO", np.where(c.po_overdue, "overdue", "on order"))
    out = c[["item_code", "description", "node_id", "inventory_class", "avail", "cover_days", "lead_time_days", "horizon_days", "p_stockout", "po_status", "po_due", "value_at_risk"]].copy()
    out["cover_days"] = out.cover_days.round(1); out["p_stockout"] = (out.p_stockout * 100).round(0)
    out["value_at_risk"] = out.value_at_risk.round(0)
    return out.rename(columns={"avail": "available", "p_stockout": "stockout_prob_%", "horizon_days": "days_to_supply"})

def filter_alerts(alerts, severities=None, types=None, owners=None, nodes=None, text=""):
    a = add_keys(alerts)
    if severities: a = a[a.severity.isin(severities)]
    if types: a = a[a.type_label.isin(types)]
    if owners: a = a[a.owner.isin(owners)]
    if nodes: a = a[a.node_id.isin(nodes)]
    if text:
        t = text.lower(); a = a[a.item_code.str.lower().str.contains(t) | a.why.str.lower().str.contains(t)]
    return a

def with_status(alerts, status_map):
    a = add_keys(alerts)
    a["status"] = a.alert_key.map(lambda k: status_map.get(k, {}).get("status", "new"))
    a["note"] = a.alert_key.map(lambda k: status_map.get(k, {}).get("note", ""))
    return a

def provision_matrix_df(cfg):
    return pd.DataFrame([(int(l), float(p)) for l, p in cfg["provision"]], columns=["up_to_days_since_last_move", "provision_pct"])

def recompute_provision(prov, matrix_df):
    m = matrix_df.dropna().sort_values("up_to_days_since_last_move")
    lims, pcts = m.up_to_days_since_last_move.tolist(), m.provision_pct.clip(0, 1).tolist()
    p = prov.copy()
    p["prov_pct"] = [next((pc for lim, pc in zip(lims, pcts) if ds <= lim), pcts[-1] if pcts else 0.0) for ds in p.days_since_move]
    p["provision"] = (p.stock_value * p.prov_pct).round(0)
    return p

def ageing_totals(res):
    a = res["ageing_by_bucket"].drop(columns="inventory_class").sum()
    return a

def eo_breakdown(res):
    k = kpi_dict(res)
    return pd.Series({"Dead stock": k["Dead stock value"], "Overstock excess": k["Overstock excess value"], "Expired or expiring": k["Expired or expiring value"]})

def category_summary(alerts, max_items=8):
    """One row per alert category, with the item codes involved (largest value first)."""
    a = add_keys(alerts[~alerts.type.isin(INFO_TYPES)])
    rows = []
    for lab, g in a.groupby("type_label"):
        g = g.sort_values("value_at_risk", ascending=False)
        items = list(dict.fromkeys(g.item_code))
        txt = ", ".join(items[:max_items]) + (f" +{len(items) - max_items} more" if len(items) > max_items else "")
        rows.append(dict(category=lab, alerts=len(g), items=len(items), value_at_risk=round(float(g.value_at_risk.sum())), item_codes=txt))
    return pd.DataFrame(rows).sort_values("value_at_risk", ascending=False).reset_index(drop=True)

def items_in_category(alerts, label):
    a = add_keys(alerts)
    a = a[a.type_label == label].copy()
    a["_r"] = a.severity.map({s: i for i, s in enumerate(SEV)})
    return a.sort_values(["_r", "value_at_risk"], ascending=[True, False])[["severity", "item_code", "description", "node_id", "value_at_risk", "why"]]
