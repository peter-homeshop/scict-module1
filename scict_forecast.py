"""
SCICT Module 1 - forecasting and recommended safety stock (prototype v0.1)
Weekly demand per item and location -> several forecast methods tested on the last 12 weeks ->
best method chosen on one-week-ahead error (RMSE) -> recommended safety stock, reorder point, min and max.
"""
import math
import numpy as np, pandas as pd

FC_CFG = dict(weeks=52, test_weeks=12, order_cover_days=30, raise_tol=1.4, lower_tol=0.7, max_lower_tol=1.5, min_value=1000,
              outflow=["issue", "sale", "production_consumption"], z={"A": 2.05, "B": 1.65, "C": 1.28}, dead_weeks=26)

# ---------------------------------------------------------------- forecast methods (each returns a one-step-ahead level)
def f_ma(y, k): return float(np.mean(y[-k:])) if len(y) else 0.0
def f_ses(y, a):
    if len(y) == 0: return 0.0
    lvl = float(y[0])
    for v in y[1:]: lvl = a * v + (1 - a) * lvl
    return lvl
def f_croston(y, a=0.1, sba=False):
    nz = np.nonzero(y)[0]
    if len(nz) == 0: return 0.0
    z, p, q = float(y[nz[0]]), float(nz[0] + 1), 1
    for v in y[nz[0] + 1:]:
        if v > 0: z = a * v + (1 - a) * z; p = a * q + (1 - a) * p; q = 1
        else: q += 1
    f = z / p
    return f * (1 - a / 2) if sba else f
def f_tsb(y, a=0.1, b=0.1):
    nz = np.nonzero(y)[0]
    if len(nz) == 0: return 0.0
    p, z = float(np.mean(y > 0)), float(y[nz[0]])
    for v in y:
        if v > 0: p = b + (1 - b) * p; z = a * v + (1 - a) * z
        else: p = (1 - b) * p
    return p * z

METHODS = {
    "Moving average 4w": lambda y: f_ma(y, 4), "Moving average 13w": lambda y: f_ma(y, 13),
    "Smoothing 0.1": lambda y: f_ses(y, 0.1), "Smoothing 0.3": lambda y: f_ses(y, 0.3),
    "Croston": lambda y: f_croston(y, 0.1), "Croston SBA": lambda y: f_croston(y, 0.1, True), "TSB": lambda y: f_tsb(y),
}

def backtest(y, fn, test_weeks):
    n = len(y); preds = np.array([fn(y[:t]) for t in range(n - test_weeks, n)]); act = y[n - test_weeks:]
    e = preds - act; tot = act.sum()
    return dict(rmse=float(np.sqrt(np.mean(e ** 2))), wape=float(np.abs(e).sum() / tot) if tot > 0 else np.nan,
                bias=float(e.sum() / tot) if tot > 0 else np.nan, preds=preds)

def weekly_matrix(cons, snap, cfg):
    c = cons[cons.transaction_type.isin(cfg["outflow"])].copy()
    start = snap - pd.Timedelta(days=cfg["weeks"] * 7 - 1)
    c = c[(c.transaction_date >= start) & (c.transaction_date <= snap)]
    c["w"] = ((c.transaction_date - start).dt.days // 7).astype(int)
    m = c.groupby(["item_code", "node_id", "w"]).quantity.sum().unstack("w", fill_value=0)
    return m.reindex(columns=range(cfg["weeks"]), fill_value=0)

def run_forecast(data, res, cfg=FC_CFG):
    im = data["Item_Master"].set_index("item_code"); rp = data["3_Replenishment"].set_index(["item_code", "node_id"])
    so = data["1_StockOnHand"]; snap = pd.to_datetime(so.snapshot_date).max()
    cons = data["2_Consumption"].copy(); cons["transaction_date"] = pd.to_datetime(cons.transaction_date)
    pat = res["classification"].set_index("item_code").demand_pattern
    W = weekly_matrix(cons, snap, cfg); rows, recs, detail = [], [], {}
    for (item, node), y in W.iterrows():
        y = y.values.astype(float)
        if y[-cfg["dead_weeks"]:].sum() == 0:
            rows.append(dict(item_code=item, node_id=node, demand_pattern=pat.get(item), method="none (no recent demand)", rmse=np.nan, wape=np.nan, bias=np.nan, forecast_per_week=0.0)); continue
        best = None
        for name, fn in METHODS.items():
            bt = backtest(y, fn, cfg["test_weeks"])
            if best is None or bt["rmse"] < best[1]["rmse"] - 1e-9: best = (name, bt)
        name, bt = best; fwk = METHODS[name](y)
        rows.append(dict(item_code=item, node_id=node, demand_pattern=pat.get(item), method=name, rmse=bt["rmse"], wape=bt["wape"], bias=bt["bias"], forecast_per_week=fwk))
        d = pd.DataFrame({"actual": y}); d["backtest_forecast"] = np.nan; d.loc[d.index[-cfg["test_weeks"]:], "backtest_forecast"] = bt["preds"]
        detail[f"{item}|{node}"] = d
        if (item, node) not in rp.index or item not in im.index: continue
        r = rp.loc[(item, node)]; it = im.loc[item]
        lt = r.get("lead_time_days"); rev = r.get("review_period_days"); rev = rev if pd.notna(rev) else 0
        if pd.isna(lt): continue
        z = cfg["z"].get(it.get("criticality") if pd.notna(it.get("criticality")) else "B", 1.65)
        fd = fwk / 7.0
        ss = int(math.ceil(z * bt["rmse"] * math.sqrt((lt + rev) / 7.0))); rop = int(math.ceil(fd * lt + ss))
        moq = r.get("moq"); moq = moq if pd.notna(moq) else 1; mult = r.get("order_multiple"); mult = mult if pd.notna(mult) and mult > 0 else 1
        q = max(moq, fd * cfg["order_cover_days"]); q = int(math.ceil(q / mult) * mult); mx = rop + q
        cur_rop, cur_ss, cur_max = r.get("reorder_point"), r.get("safety_stock"), r.get("max_qty")
        act = []; cost = float(it.unit_cost); big = lambda a, b: abs(a - b) * cost >= cfg["min_value"]   # ignore tiny money changes
        if pd.notna(cur_rop) and rop > cur_rop * cfg["raise_tol"] and big(rop, cur_rop): act.append("Raise reorder point")
        elif pd.notna(cur_rop) and rop < cur_rop * cfg["lower_tol"] and big(rop, cur_rop): act.append("Lower reorder point")
        if pd.notna(cur_max) and mx * cfg["max_lower_tol"] < cur_max and big(mx, cur_max): act.append("Lower max level")
        elif pd.notna(cur_max) and mx > cur_max * cfg["raise_tol"] and big(mx, cur_max): act.append("Raise max level")
        recs.append(dict(item_code=item, node_id=node, description=it.description, inventory_class=it.inventory_class, criticality=it.get("criticality"),
            lead_time_days=lt, service_level_pct=round(100 * (0.98 if z > 2 else 0.95 if z > 1.5 else 0.90)), forecast_per_day=round(fd, 2), forecast_error_per_week=round(bt["rmse"], 2),
            current_reorder_point=cur_rop, recommended_reorder_point=rop, current_safety_stock=cur_ss, recommended_safety_stock=ss,
            current_max=cur_max, recommended_max=mx, safety_stock_value_change=round((ss - (cur_ss if pd.notna(cur_ss) else 0)) * cost),
            max_value_change=round((mx - (cur_max if pd.notna(cur_max) else 0)) * cost), action=", ".join(act) if act else "No change", method=name))
    fc = pd.DataFrame(rows).merge(im[["description", "inventory_class"]], left_on="item_code", right_index=True, how="left")
    rec = pd.DataFrame(recs)
    ok = fc[fc.rmse.notna()]
    tot_w = ok.assign(w=ok.wape.fillna(0) * ok.forecast_per_week).w.sum() / max(ok.forecast_per_week.sum(), 1e-9)
    summary = dict(item_locations=len(fc), forecasted=len(ok), no_recent_demand=int((fc.method.str.startswith("none")).sum()),
                   weighted_wape=round(float(tot_w), 3), median_bias=round(float(ok.bias.median()), 3) if len(ok) else np.nan,
                   raise_rop=int(rec.action.str.contains("Raise reorder").sum()) if len(rec) else 0, lower_rop=int(rec.action.str.contains("Lower reorder").sum()) if len(rec) else 0,
                   lower_max=int(rec.action.str.contains("Lower max").sum()) if len(rec) else 0,
                   ss_added=float(rec.safety_stock_value_change.clip(lower=0).sum()) if len(rec) else 0.0, ss_released=float(-rec.safety_stock_value_change.clip(upper=0).sum()) if len(rec) else 0.0,
                   max_released=float(-rec.max_value_change.clip(upper=0).sum()) if len(rec) else 0.0)
    return dict(forecasts=fc, recommendations=rec, detail=detail, summary=summary)
