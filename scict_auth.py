"""
SCICT login (prototype v0.1)
A simple username and password gate with roles. Users are kept in the app's Secrets, never in the code:

    [users.peter]
    password = "June022011"
    role = "admin"

Passwords can also be stored as "sha256:<hex of the password>". Without any [users] in Secrets the login is off (demo mode).
Roles: executive, planning, finance, admin. This is a basic gate for a pilot, not single sign-on: no password reset, no two-step check.
"""
import hashlib, hmac, time

ALL_PAGES = ["Executive", "Planning", "Finance", "Daily briefing", "Alert centre", "History", "Data quality", "Map my data", "Settings"]
ROLE_PAGES = {
    "executive": ["Executive", "Daily briefing", "Alert centre", "History"],
    "planning": ["Planning", "Daily briefing", "Alert centre", "History", "Data quality"],
    "finance": ["Finance", "Daily briefing", "Alert centre", "History"],
    "admin": ALL_PAGES,
}
ACTIONS = {"save_snapshot": {"admin", "planning"}, "settings": {"admin"}}
MAX_FAILS = 5

def _users(st):
    try: u = st.secrets.get("users")
    except Exception: u = None
    return u if u else None

def check_password(stored, given):
    stored = str(stored)
    if stored.startswith("sha256:"): return hmac.compare_digest(stored[7:].strip().lower(), hashlib.sha256(given.encode()).hexdigest())
    return hmac.compare_digest(stored.encode(), given.encode())

def require_login(st):
    """Returns the signed-in user {name, role}. Shows the sign-in form and stops the page when nobody is signed in."""
    users = _users(st)
    if users is None: return dict(name="demo", role="admin", open=True)
    u = st.session_state.get("user")
    if u: return u
    st.title("SCICT Inventory Intelligence")
    st.caption("Sign in to continue.")
    if st.session_state.get("login_fails", 0) >= MAX_FAILS:
        st.error("Too many failed attempts in this session. Close the tab and try again later."); st.stop()
    with st.form("login"):
        name = st.text_input("Username"); pw = st.text_input("Password", type="password"); go = st.form_submit_button("Sign in")
    if go:
        rec = users.get(name.strip().lower())
        if rec and check_password(rec.get("password", ""), pw):
            st.session_state["user"] = dict(name=name.strip().lower(), role=str(rec.get("role", "viewer")).lower()); st.session_state["login_fails"] = 0; st.rerun()
        else:
            st.session_state["login_fails"] = st.session_state.get("login_fails", 0) + 1; time.sleep(1); st.error("Wrong username or password.")
    st.stop()

def allowed_pages(user, all_pages=ALL_PAGES):
    ok = ROLE_PAGES.get(user.get("role"), ["Executive"])
    return [p for p in all_pages if p in ok]

def can(user, action):
    return user.get("role") in ACTIONS.get(action, {"admin"})

def sidebar_box(st, user):
    if user.get("open"):
        st.sidebar.caption("Login is off: anyone with the link has full access.")
    else:
        st.sidebar.caption(f"Signed in as {user['name']} ({user['role']})")
        if st.sidebar.button("Sign out"):
            st.session_state.pop("user", None); st.rerun()
