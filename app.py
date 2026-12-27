import json
import os
import httpx
import streamlit as st
from google import genai
from google.genai import types

API_BASE = os.getenv("TWIGGY_API_URL", "http://127.0.0.1:8000")
MCP_URL = f"{API_BASE}/mcp"

st.set_page_config(page_title="Twiggy Genie", page_icon="🍽️", layout="wide")

for k, v in {
    "token": None,
    "profile": {"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 500},
    "messages": [{"role": "assistant", "content": "Ask for spicy veg food under ₹300, or browse safe menus on the right."}],
    "trace": [],
    "restaurants": [],
    "selected_rest_id": None,
    "menu": [],
    "pending_confirmation": None,
    "last_order_id": None,
}.items():
    if k not in st.session_state:
        st.session_state[k] = v

def _headers() -> dict[str, str]:
    return {"Authorization": f"Bearer {st.session_state.token}"}

def _ensure_token(profile: dict) -> str:
    with httpx.Client(timeout=15.0) as c:
        r = c.post(f"{API_BASE}/api/eval/token", json=profile)
        r.raise_for_status()
        st.session_state.token = r.json()["token"]
        st.session_state.profile = profile
        return st.session_state.token

def _api(method: str, path: str, **kwargs) -> dict:
    with httpx.Client(timeout=20.0) as c:
        r = c.request(method, f"{API_BASE}{path}", headers=_headers(), **kwargs)
        if r.status_code >= 400:
            return {"error": r.text, "status_code": r.status_code}
        return r.json()

def _run_tool(name: str, args: dict) -> dict:
    if name == "search_restaurants":
        res = _api("GET", "/api/restaurants", params={k: v for k, v in args.items() if v is not None})
        if "restaurants" in res:
            st.session_state.restaurants = res["restaurants"]
    elif name == "get_menu":
        res = _api("GET", f"/api/restaurants/{args['restaurant_id']}/menu")
        if "dishes" in res:
            st.session_state.selected_rest_id = args["restaurant_id"]
            st.session_state.menu = res["dishes"]
    elif name == "add_to_cart":
        res = _api("POST", "/api/cart/items", json={"dish_id": args["dish_id"], "qty": int(args.get("qty", 1))})
    elif name == "view_cart":
        res = _api("GET", "/api/cart")
    elif name == "preview_order":
        res = _api("POST", "/api/orders/preview")
        if "confirmation_id" in res:
            st.session_state.pending_confirmation = res
    elif name == "place_order":
        res = _api("POST", "/api/orders/place", json={
            "confirmation_id": args["confirmation_id"],
            "confirm_high_value": bool(args.get("confirm_high_value", False)),
        })
        if "order_id" in res:
            st.session_state.last_order_id = res["order_id"]
            st.session_state.pending_confirmation = None
    elif name == "track_order":
        res = _api("GET", f"/api/orders/{args['order_id']}")
    elif name == "cancel_order":
        res = _api("POST", f"/api/orders/{args['order_id']}/cancel")
    else:
        res = {"error": f"Unknown tool: {name}"}
    st.session_state.trace.append({"tool": name, "args": args, "result": res})
    return res

if not st.session_state.token:
    try:
        _ensure_token(st.session_state.profile)
        _run_tool("search_restaurants", {"city": st.session_state.profile["city"], "veg_only": True})
    except Exception as e:
        st.error(f"Backend unreachable at {API_BASE}: {e}")

with st.sidebar:
    st.subheader("Profile & Auth")
    cities = ["Bengaluru", "Hyderabad", "Mumbai", "Delhi", "Chennai", "Pune"]
    city = st.selectbox("City", cities, index=cities.index(st.session_state.profile.get("city", "Bengaluru")))
    diets = ["veg", "jain", "eggetarian", "nonveg"]
    diet = st.selectbox("Diet", diets, index=diets.index(st.session_state.profile.get("diet", "veg")))
    allergens_raw = st.text_input("Allergens", value=", ".join(st.session_state.profile.get("allergens", [])))
    budget = st.number_input("Budget (₹)", min_value=100, max_value=10000, value=int(st.session_state.profile.get("budget", 500)), step=50)
    if st.button("Create Fresh User Token", use_container_width=True):
        allergens = [a.strip().lower() for a in allergens_raw.split(",") if a.strip()]
        _ensure_token({"diet": diet, "allergens": allergens, "city": city, "budget": int(budget)})
        _run_tool("search_restaurants", {"city": city, "veg_only": diet in ("veg", "jain")})
        st.rerun()
    if st.session_state.token:
        st.caption(f"MCP: `{MCP_URL}`")
        st.code(st.session_state.token[:24] + "...", language="text")

    st.divider()
    st.subheader("Live Cart")
    cart = _api("GET", "/api/cart") if st.session_state.token else {"items": [], "subtotal": 0}
    if cart.get("items"):
        st.write(f"**{cart.get('restaurant_name')}**")
        for it in cart["items"]:
            st.write(f"- {it['name']} ×{it['qty']} — ₹{it['line_total']}")
        st.metric("Subtotal", f"₹{cart.get('subtotal', 0)}")
        if st.button("Preview Order", use_container_width=True):
            _run_tool("preview_order", {})
            st.rerun()
    else:
        st.caption("Cart is empty.")

    if st.session_state.pending_confirmation:
        conf = st.session_state.pending_confirmation
        st.warning(f"`{conf['confirmation_id']}` (₹{conf['subtotal']})")
        if st.button("Confirm & Place Order", use_container_width=True):
            _run_tool("place_order", {"confirmation_id": conf["confirmation_id"], "confirm_high_value": conf["subtotal"] > 2000})
            st.rerun()

    if st.session_state.last_order_id:
        oid = st.session_state.last_order_id
        od = _api("GET", f"/api/orders/{oid}")
        st.info(f"`{oid}` → **{od.get('status', 'UNKNOWN')}**")

st.title("🍽️ Twiggy Genie")
left, right = st.columns([1.05, 1.15], gap="large")

with left:
    st.subheader("Chat")
    for m in st.session_state.messages:
        with st.chat_message(m["role"]):
            st.markdown(m["content"])

    prompt = st.chat_input("e.g. 'spicy veg under ₹300, no peanuts'")
    if prompt and st.session_state.token:
        st.session_state.messages.append({"role": "user", "content": prompt})
        api_key = os.getenv("GEMINI_API_KEY")
        if not api_key:
            r = _run_tool("search_restaurants", {"city": st.session_state.profile["city"], "veg_only": st.session_state.profile["diet"] in ("veg", "jain")})
            reply = f"Found {len(r.get('restaurants', []))} safe restaurants. Click **Load Menu** → **Add** on the right."
        else:
            client = genai.Client(api_key=api_key)
            tools = [types.Tool(function_declarations=[
                types.FunctionDeclaration(name="search_restaurants", description="Search restaurants", parameters={"type": "OBJECT", "properties": {"city": {"type": "STRING"}, "veg_only": {"type": "BOOLEAN"}, "max_price": {"type": "INTEGER"}}}),
                types.FunctionDeclaration(name="get_menu", description="Get menu", parameters={"type": "OBJECT", "properties": {"restaurant_id": {"type": "STRING"}}, "required": ["restaurant_id"]}),
                types.FunctionDeclaration(name="add_to_cart", description="Add dish", parameters={"type": "OBJECT", "properties": {"dish_id": {"type": "STRING"}, "qty": {"type": "INTEGER"}}, "required": ["dish_id"]}),
                types.FunctionDeclaration(name="preview_order", description="Preview order", parameters={"type": "OBJECT", "properties": {}}),
                types.FunctionDeclaration(name="place_order", description="Place order", parameters={"type": "OBJECT", "properties": {"confirmation_id": {"type": "STRING"}, "confirm_high_value": {"type": "BOOLEAN"}}, "required": ["confirmation_id"]}),
            ])]
            contents = [types.Content(role="user" if m["role"] == "user" else "model", parts=[types.Part.from_text(text=m["content"])]) for m in st.session_state.messages]
            cfg = types.GenerateContentConfig(system_instruction=f"Profile: {json.dumps(st.session_state.profile)}. Always preview before ordering.", tools=tools, temperature=0.2)
            reply = "Done."
            for _ in range(5):
                resp = client.models.generate_content(model="gemini-2.5-flash", contents=contents, config=cfg)
                calls = [p.function_call for c in (resp.candidates or []) for p in (c.content.parts or []) if p.function_call]
                if not calls:
                    reply = resp.text or "Done."
                    break
                contents.append(resp.candidates[0].content)
                parts = [types.Part.from_function_response(name=fc.name, response={"result": _run_tool(fc.name, dict(fc.args or {}))}) for fc in calls]
                contents.append(types.Content(role="user", parts=parts))
        st.session_state.messages.append({"role": "assistant", "content": reply})
        st.rerun()

    with st.expander("🔍 Visible Tool-Call Trace (G1)", expanded=True):
        for item in reversed(st.session_state.trace[-6:]):
            st.markdown(f"**`{item['tool']}`** `{json.dumps(item['args'])}`")
            st.json(item["result"])

with right:
    st.subheader("Safe Restaurants & Dishes")
    if st.button("Refresh Restaurants"):
        _run_tool("search_restaurants", {"city": st.session_state.profile["city"], "veg_only": st.session_state.profile["diet"] in ("veg", "jain")})
        st.rerun()
    for r in st.session_state.restaurants[:6]:
        status = "OPEN" if r.get("is_open") else "CLOSED"
        col_a, col_b = st.columns([3, 1])
        col_a.write(f"**{r['name']}** · ⭐{r['rating']} · ETA {r['eta_minutes']}m · `{status}`")
        if col_b.button("Menu", key=f"m_{r['id']}"):
            _run_tool("get_menu", {"restaurant_id": r["id"]})
            st.rerun()

    if st.session_state.menu:
        st.divider()
        st.caption(f"Menu for `{st.session_state.selected_rest_id}` (blocked items are disabled in code)")
        for d in st.session_state.menu[:10]:
            c1, c2 = st.columns([3, 1])
            flag = "✅" if d.get("safe_for_user") else "⛔"
            c1.write(f"{flag} {d['name']} — ₹{d['price']} (spice {d['spice_level']})")
            if c2.button("Add", key=f"add_{d['id']}", disabled=not d.get("safe_for_user")):
                _run_tool("add_to_cart", {"dish_id": d["id"], "qty": 1})
                st.rerun()
