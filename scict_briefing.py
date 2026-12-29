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
                 largest_overstock=_rows(al, {"overstock"}, 3), expired_or_expiring=_rows(al, {"expired_stock", "expiry_risk"}, 3))
    if changes: f["changes_since_previous_snapshot"] = changes
    return f

def _line(r): return f"- {r['severity'].capitalize()}: {r['type']}, {r['item']} {r['description']} at {r['location']}, {_m(r['value'])} [{r['alert_id']}]"

def template_text(f, role=None):
    role = role or f["role"]; out = [f"Daily briefing for {role}, stock snapshot {f['snapshot_date']}", ""]
    out.append(f"There are {f['critical_alerts']} critical and {f['high_alerts']} high alerts out of {f['total_alerts']}. Health score {f['health_score_out_of_100']} out of 100.")
    ch = f.get("changes_since_previous_snapshot")
    if ch:
        out.append(f"Since the saved snapshot of {ch['previous_snapshot_date']}: {ch['new_alerts']} new alerts, {ch['resolved_alerts']} resolved, {ch['worsened_alerts']} worse and {ch['improved_alerts']} better.")
        out += [f"- New: {r['severity']} {r['item']} {r['description']} at {r['location']}, {_m(r['value'])} [{r['alert_id']}]" for r in ch["biggest_new"]]
    out.append("")
    if role == "Executive":
        out.append(f"Owned inventory is {_m(f['owned_inventory_value'])}, equal to {f['days_inventory_outstanding']} days of demand. Excess and obsolete stock is {f['excess_and_obsolete_percent']}% of owned value, and the provision required is {_m(f['provision_required'])}.")
        out += ["", "Needs attention first:"] + [_line(r) for r in f["top_risks"]]
        out += ["", "Where the value is concentrated:"] + [f"- {c['category']}: {c['alerts']} alerts, {_m(c['value'])}" for c in f["biggest_categories_by_value"]]
    elif role == "Planning":
        out.append("Stockout risks:")
        out += [f"- {r['severity'].capitalize()}: {r['item']} {r['description']} at {r['location']}: {r['stockout_probability_percent']}% chance of running out, {r['cover_days']} days of cover against a {r['lead_time_days']}-day lead time, {r['supply']} [{r['alert_id']}]" for r in f["stockout_risks"]] or ["- None above the alert threshold."]
        if f["demand_spikes"]: out += ["", "Demand spikes:"] + [_line(r) for r in f["demand_spikes"]]
        if f["overdue_purchase_orders"]: out += ["", "Overdue purchase orders:"] + [f"- {r['item']} {r['description']} at {r['location']}: {r['detail']} [{r['alert_id']}]" for r in f["overdue_purchase_orders"]]
        if f["expiry_issues"]: out += ["", "Expiry:"] + [f"- {r['item']} {r['description']} at {r['location']}: {r['detail']} [{r['alert_id']}]" for r in f["expiry_issues"]]
        fr = f["forecast_recommendations"]
        out += ["", f"Forecast review: {fr['reorder_points_to_raise']} reorder points to raise, {fr['reorder_points_to_lower']} to lower and {fr['max_levels_to_lower']} max levels to lower (see the Forecast and safety stock tab)."]
        if f["rotation_breaches"]: out.append(f"FIFO or FEFO rotation was broken on {f['rotation_breaches']} item-locations.")
    else:
        out.append(f"Owned inventory is {_m(f['owned_inventory_value'])}. Held stock is {_m(f['held_value'])}, stock in transit {_m(f['in_transit_value'])}, and consignment stock not owned {_m(f['consignment_value_not_owned'])}.")
        out.append(f"Provision required is {_m(f['provision_required'])}. Excess and obsolete stock is {f['excess_and_obsolete_percent']}% of owned value: dead stock {_m(f['dead_stock_value'])}, overstock excess {_m(f['overstock_excess_value'])}, expired or expiring {_m(f['expired_or_expiring_value'])}.")
        for title, key in [("Largest dead stock:", "largest_dead_stock"), ("Largest overstock:", "largest_overstock"), ("Expired or expiring:", "expired_or_expiring")]:
            if f[key]: out += ["", title] + [_line(r) for r in f[key]]
    out += ["", "Figures come from the latest stock upload. Alert IDs in square brackets match the Alert centre."]
    return "\n".join(out)

# ------------------------------------------------------------------ optional AI wording
def _nums(text):
    t = re.sub(r"[A-Z]{2,}-\d+", " ", text); t = re.sub(r"\d{4}-\d{2}-\d{2}", " ", t)
    return {x.replace(",", "").rstrip(".") for x in re.findall(r"\d[\d,]*\.?\d*", t)}

def unsupported_numbers(ai_text, facts):
    return sorted(_nums(ai_text) - _nums(json.dumps(facts)))

def ask_ai(facts, role, api_key, model="claude-haiku-5-5", timeout=40):
    """Returns (text, None) on success or (None, reason). Only the facts are sent, never the workbook."""
    system = (f"You write a short daily inventory briefing for the {role}. Use only the facts in the JSON. Do not invent items, causes or numbers, and copy every number exactly "
              "as written without rounding or converting units. Put the alert ID in square brackets after each point. About 150 words, plain language, most urgent issue first. "
              "If something is not in the facts, do not mention it.")
    body = json.dumps(dict(model=model, max_tokens=700, system=system, messages=[dict(role="user", content=json.dumps(facts))])).encode()
    req = urllib.request.Request("https://api.anthropic.com/v1/messages", data=body, method="POST",
                                 headers={"content-type": "application/json", "x-api-key": api_key, "anthropic-version": "2023-06-01"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as r: data = json.loads(r.read().decode())
    except urllib.error.HTTPError as e:
        return None, f"The AI service returned an error ({e.code}). Check the key, the credits and the model name."
    except Exception as e:
        return None, f"Could not reach the AI service ({type(e).__name__})."
    text = "".join(b.get("text", "") for b in data.get("content", []) if b.get("type") == "text").strip()
    if not text: return None, "The AI service returned no text."
    bad = unsupported_numbers(text, facts)
    if bad: return None, "The AI text contained figures that are not in the data (" + ", ".join(bad[:5]) + "), so it was not used."
    return text, None
