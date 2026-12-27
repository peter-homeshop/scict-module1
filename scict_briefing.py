"""
SCICT Module 1 - daily briefing (prototype v0.1)
1. build_facts: the day's facts per role, taken only from the engine output (each point carries its alert ID).
2. template_text: a plain-language briefing written from those facts. Works with no AI and no key.
3. ask_ai: optional. Sends only the facts to the Anthropic API, then rejects any text that contains a figure not in the facts.
"""
import json, re, urllib.request, urllib.error
import pandas as pd
import scict_views as vw

ROLES = ["Executive", "Planning", "Finance"]
INFO = {"consignment_stock", "in_transit"}
def _m(v): return f"{float(v):,.0f}"

def _rows(al, types, n=5):
    a = al[al.type.isin(types)].copy()
    a["_r"] = a.severity.map({s: i for i, s in enumerate(vw.SEV)})
    a = a.sort_values(["_r", "value_at_risk"], ascending=[True, False]).head(n)
    return [dict(alert_id=r.alert_id, severity=r.severity, type=vw.TYPE_LABEL.get(r.type, r.type), item=r.item_code, description=r.description,
                 location=r.node_id, value=round(float(r.value_at_risk)), detail=r.why) for r in a.itertuples()]

def changes_facts(cmp, al_keyed, prev_date):
    """cmp comes from scict_store.compare_alerts; al_keyed is the current alerts with an alert_key column (to look up alert IDs)."""
    ids = dict(zip(al_keyed.alert_key, al_keyed.alert_id))
    top = cmp["new"].sort_values("value_at_risk", ascending=False).head(3)
    return dict(previous_snapshot_date=str(prev_date), new_alerts=int(cmp["counts"]["new"]), resolved_alerts=int(cmp["counts"]["resolved"]), worsened_alerts=int(cmp["counts"]["worse"]), improved_alerts=int(cmp["counts"]["better"]),
                biggest_new=[dict(alert_id=ids.get(r.alert_key, ""), severity=r.severity, item=r.item_code, description=r.description, location=r.node_id, value=round(float(r.value_at_risk))) for r in top.itertuples()])

def build_facts(res, al, fc_out, role, changes=None):
    k = vw.kpi_dict(res); act = al[~al.type.isin(INFO)]
    f = dict(role=role, snapshot_date=str(k["Snapshot date"]), health_score_out_of_100=round(vw.health_score(al)),
             critical_alerts=int((act.severity == "critical").sum()), high_alerts=int((act.severity == "high").sum()), total_alerts=int(len(act)))
    if role == "Executive":
        cs = vw.category_summary(al).head(3)
        f.update(owned_inventory_value=round(k["Owned usable inventory value"]), days_inventory_outstanding=k["Days inventory outstanding (DIO)"],
                 excess_and_obsolete_percent=k["Excess and obsolete as % of owned value"], provision_required=round(k["Provision required (ageing matrix)"]),
                 top_risks=_rows(act, set(act.type), 5), biggest_categories_by_value=[dict(category=r.category, alerts=int(r.alerts), value=int(r.value_at_risk)) for r in cs.itertuples()])
    elif role == "Planning":
        cov = res["cover"].set_index(["item_code", "node_id"]); so = []
        for r in _rows(al, {"stockout_risk"}, 4):
            c = cov.loc[(r["item"], r["location"])]
            so.append(dict(alert_id=r["alert_id"], severity=r["severity"], item=r["item"], description=r["description"], location=r["location"],
                           stockout_probability_percent=round(100 * float(c.p_stockout)), cover_days=round(float(c.cover_days), 1), lead_time_days=int(c.lead_time_days),
                           supply=("open PO overdue" if bool(c.po_overdue) else "open PO on order" if pd.notna(c.po_due) else "no open PO")))
        s = fc_out["summary"]
        f.update(stockout_risks=so, demand_spikes=_rows(al, {"demand_spike"}, 2), overdue_purchase_orders=_rows(al, {"overdue_po"}, 2),
                 expiry_issues=_rows(al, {"expired_stock", "expiry_risk"}, 2), rotation_breaches=int((al.type == "rotation_breach").sum()),
                 forecast_recommendations=dict(reorder_points_to_raise=s["raise_rop"], reorder_points_to_lower=s["lower_rop"], max_levels_to_lower=s["lower_max"]))
    else:
        f.update(owned_inventory_value=round(k["Owned usable inventory value"]), held_value=round(k["Held (quarantine/blocked) value"]), in_transit_value=round(k["In-transit value"]),
                 consignment_value_not_owned=round(k["Consignment value (not owned)"]), provision_required=round(k["Provision required (ageing matrix)"]),
                 dead_stock_value=round(k["Dead stock value"]), overstock_excess_value=round(k["Overstock excess value"]), expired_or_expiring_value=round(k["Expired or expiring value"]),
                 excess_and_obsolete_percent=k["Excess and obsolete as % of owned value"], largest_dead_stock=_rows(al, {"dead_stock"}, 3),
