"""
SCICT storage and history (prototype v0.1)
Keeps alert statuses, settings and saved snapshots. Two backends with the same methods:
  SupabaseStore - saves to a Supabase (Postgres) project through its REST interface; needs SUPABASE_URL and SUPABASE_KEY in the app's Secrets.
  MemoryStore   - used when no database is set up; lasts only for the browser session.
compare_alerts() works out what is new, resolved, worse or better between two sets of alerts.
"""
import json, datetime, urllib.request, urllib.parse, urllib.error
import pandas as pd

INFO = {"consignment_stock", "in_transit"}
SEV_RANK = {"low": 0, "medium": 1, "high": 2, "critical": 3}
SNAP_COLS = ["alert_key", "type", "severity", "item_code", "description", "node_id", "value_at_risk"]

class StoreError(Exception): pass

def _records(df): return json.loads(df.to_json(orient="records", date_format="iso"))
def _py(v): return v.item() if hasattr(v, "item") else v
def _dedupe(alerts):
    """One row per alert_key (several overdue PO lines can share a key); keeps the largest value."""
    return alerts[SNAP_COLS].sort_values("value_at_risk", ascending=False).drop_duplicates("alert_key").reset_index(drop=True)
def kpi_dict(kpis_df): return {str(k): _py(v) for k, v in zip(kpis_df.kpi, kpis_df.value)}

# ------------------------------------------------------------------ session-only backend
class MemoryStore:
    persistent = False; name = "this browser session only"
    def __init__(self, state): self.s = state.setdefault("_store", dict(status={}, snaps={}, settings=None, seq=0))
    def load_statuses(self): return {k: dict(v) for k, v in self.s["status"].items()}
    def save_status(self, key, status, note, user=""): self.s["status"][key] = dict(status=status, note=note)
    def save_snapshot(self, snapshot_date, label, kpis, alerts):
        key = (str(snapshot_date), label)
        sid = next((i for i, x in self.s["snaps"].items() if (x["snapshot_date"], x["label"]) == key), None)
        if sid is None: self.s["seq"] += 1; sid = self.s["seq"]
        self.s["snaps"][sid] = dict(id=sid, snapshot_date=key[0], label=label, saved_at=datetime.datetime.now().isoformat(timespec="seconds"), kpis=dict(kpis), alerts=_dedupe(alerts))
        return sid
    def list_snapshots(self):
        rows = [{k: v for k, v in x.items() if k != "alerts"} for x in self.s["snaps"].values()]
        return pd.DataFrame(rows, columns=["id", "snapshot_date", "label", "saved_at", "kpis"]).sort_values(["snapshot_date", "saved_at"], ascending=False).reset_index(drop=True)
    def load_snapshot_alerts(self, sid): return self.s["snaps"][int(sid)]["alerts"].copy()
    def load_settings(self): return self.s["settings"]
    def save_settings(self, cfg, prov): self.s["settings"] = (json.loads(json.dumps(cfg)), prov)

# ------------------------------------------------------------------ Supabase backend (REST)
class SupabaseStore:
    persistent = True; name = "Supabase"
    def __init__(self, url, key, timeout=20):
        self.base = url.rstrip("/") + "/rest/v1/"; self.key = key; self.timeout = timeout
    def _call(self, method, table, params=None, body=None, prefer=None):
        url = self.base + table + (("?" + urllib.parse.urlencode(params)) if params else "")
        h = {"apikey": self.key, "Authorization": "Bearer " + self.key, "Content-Type": "application/json"}
        if prefer: h["Prefer"] = prefer
        req = urllib.request.Request(url, data=None if body is None else json.dumps(body, default=str).encode(), method=method, headers=h)
        try:
            with urllib.request.urlopen(req, timeout=self.timeout) as r: raw = r.read().decode()
            return json.loads(raw) if raw else None
        except urllib.error.HTTPError as e:
            raise StoreError(f"Database error {e.code}: {e.read().decode()[:200]}")
        except Exception as e:
            raise StoreError(f"Could not reach the database ({type(e).__name__}).")
    def load_statuses(self):
        rows = self._call("GET", "scict_alert_status", {"select": "alert_key,status,note"}) or []
        return {r["alert_key"]: dict(status=r["status"], note=r.get("note") or "") for r in rows}
    def save_status(self, key, status, note, user=""):
        self._call("POST", "scict_alert_status", {"on_conflict": "alert_key"}, [dict(alert_key=key, status=status, note=note, updated_by=user, updated_at=datetime.datetime.utcnow().isoformat())], "resolution=merge-duplicates,return=minimal")
    def save_snapshot(self, snapshot_date, label, kpis, alerts):
        row = self._call("POST", "scict_snapshots", {"on_conflict": "snapshot_date,label"}, [dict(snapshot_date=str(snapshot_date), label=label, kpis=kpis)], "resolution=merge-duplicates,return=representation")
        sid = row[0]["id"]
        self._call("DELETE", "scict_snapshot_alerts", {"snapshot_id": f"eq.{sid}"}, prefer="return=minimal")
        recs = [dict(r, snapshot_id=sid) for r in _records(_dedupe(alerts))]
        if recs: self._call("POST", "scict_snapshot_alerts", None, recs, "return=minimal")
        return sid
    def list_snapshots(self):
        rows = self._call("GET", "scict_snapshots", {"select": "id,snapshot_date,label,saved_at,kpis", "order": "snapshot_date.desc,saved_at.desc"}) or []
        return pd.DataFrame(rows, columns=["id", "snapshot_date", "label", "saved_at", "kpis"])
    def load_snapshot_alerts(self, sid):
        rows = self._call("GET", "scict_snapshot_alerts", {"select": ",".join(SNAP_COLS), "snapshot_id": f"eq.{int(sid)}"}) or []
        return pd.DataFrame(rows, columns=SNAP_COLS)
    def load_settings(self):
        rows = self._call("GET", "scict_settings", {"select": "cfg,prov_matrix", "id": "eq.1"}) or []
        return (rows[0]["cfg"], rows[0].get("prov_matrix")) if rows else None
    def save_settings(self, cfg, prov):
        self._call("POST", "scict_settings", {"on_conflict": "id"}, [dict(id=1, cfg=json.loads(json.dumps(cfg)), prov_matrix=prov, updated_at=datetime.datetime.utcnow().isoformat())], "resolution=merge-duplicates,return=minimal")

def get_store(st):
    try: url, key = st.secrets.get("SUPABASE_URL"), st.secrets.get("SUPABASE_KEY")
    except Exception: url = key = None
    return SupabaseStore(url, key) if url and key else MemoryStore(st.session_state)

# ------------------------------------------------------------------ comparing two sets of alerts
def compare_alerts(prev, cur, value_jump=0.2, min_jump=1000):
    """prev, cur: DataFrames with alert_key, severity, value_at_risk, type, item_code, description, node_id (information-only types are ignored)."""
    p = prev[~prev.type.isin(INFO)].drop_duplicates("alert_key").set_index("alert_key"); c = cur[~cur.type.isin(INFO)].drop_duplicates("alert_key").set_index("alert_key")
    both = c.index.intersection(p.index)
    ps, cs = p.loc[both, "severity"].map(SEV_RANK), c.loc[both, "severity"].map(SEV_RANK)
    pv, cv = p.loc[both, "value_at_risk"].astype(float), c.loc[both, "value_at_risk"].astype(float)
    worse = both[(cs > ps) | ((cs == ps) & (cv > pv * (1 + value_jump) + min_jump))]
    better = both[(cs < ps) | ((cs == ps) & (cv < pv * (1 - value_jump) - min_jump))]
    out = dict(new=c.loc[c.index.difference(p.index)].reset_index(), resolved=p.loc[p.index.difference(c.index)].reset_index(), worse=c.loc[worse].reset_index(), better=c.loc[better].reset_index())
    out["worse"]["was_severity"] = p.loc[worse, "severity"].values; out["worse"]["was_value"] = pv.loc[worse].values
    out["better"]["was_severity"] = p.loc[better, "severity"].values; out["better"]["was_value"] = pv.loc[better].values
    out["counts"] = {k: len(out[k]) for k in ("new", "resolved", "worse", "better")}; out["counts"]["unchanged"] = len(both) - len(worse) - len(better)
    return out

def kpi_trend(snaps, names=("Owned usable inventory value", "Days inventory outstanding (DIO)", "Excess and obsolete as % of owned value", "Critical alerts", "High alerts", "Provision required (ageing matrix)")):
    rows = []
    for r in snaps.itertuples():
        k = r.kpis if isinstance(r.kpis, dict) else json.loads(r.kpis)
        rows.append({"snapshot": f"{r.snapshot_date} {r.label}".strip(), **{n: k.get(n) for n in names}})
    return pd.DataFrame(rows).iloc[::-1].set_index("snapshot")
