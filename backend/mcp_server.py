import json
import time
import uuid
from typing import Any

from fastmcp import FastMCP
from fastmcp.server.dependencies import get_http_headers

from backend.db import get_conn
from backend.guardrails import (
    check_dish_safety,
    estimate_eta_minutes,
    parse_allergens,
    requires_high_value_reconfirm,
    sanitize_description,
)

CITY_COORDS = {
    "Bengaluru": (12.9716, 77.5946),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}
ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]

mcp = FastMCP("Twiggy Genie MCP")

def _auth_user() -> dict[str, Any]:
    headers = get_http_headers() or {}
    auth = headers.get("authorization") or headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        raise PermissionError("Missing Bearer token in MCP Authorization header.")
    token = auth.split(" ", 1)[1].strip()
    with get_conn() as conn:
        row = conn.execute(
            """
            SELECT u.* FROM tokens t
            JOIN users u ON u.id = t.user_id
            WHERE t.token = ?
            """,
            (token,),
        ).fetchone()
    if not row:
        raise PermissionError("Invalid Bearer token.")
    user = dict(row)
    user["allergens"] = parse_allergens(user.get("allergens_json", "[]"))
    return user

def _cart_snapshot(conn, user_id: str) -> dict[str, Any]:
    rows = conn.execute(
        """
        SELECT c.dish_id, c.restaurant_id, c.qty, d.name, d.price, d.veg_type, d.allergens_json, r.name AS restaurant_name, r.is_open
        FROM cart_items c
        JOIN dishes d ON d.id = c.dish_id
        JOIN restaurants r ON r.id = c.restaurant_id
        WHERE c.user_id = ?
        """,
        (user_id,),
    ).fetchall()
    items, subtotal, rest_id, rest_name, is_open = [], 0, None, None, True
    for r in rows:
        lt = r["price"] * r["qty"]
        subtotal += lt
        rest_id, rest_name, is_open = r["restaurant_id"], r["restaurant_name"], bool(r["is_open"])
        items.append({
            "dish_id": r["dish_id"],
            "name": r["name"],
            "qty": r["qty"],
            "price": r["price"],
            "line_total": lt,
            "veg_type": r["veg_type"],
            "allergens": parse_allergens(r["allergens_json"]),
        })
    return {"restaurant_id": rest_id, "restaurant_name": rest_name, "is_open": is_open, "items": items, "subtotal": subtotal}

@mcp.tool()
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float = 0.0,
    max_eta: int | None = None,
) -> dict[str, Any]:
    """Search Twiggy restaurants filtered by diet/allergens, cuisine, price, rating, and ETA."""
    user = _auth_user()
    target_city = city or user["city"]
    ulat, ulng = CITY_COORDS.get(target_city, (12.9716, 77.5946))
    out = []
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?) AND rating >= ?", (target_city, min_rating)).fetchall()
        for r in rows:
            rd = dict(r)
            if cuisine and cuisine.lower() not in rd["cuisine"].lower():
                continue
            dishes = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (rd["id"],)).fetchall()
            safe = []
            for d in dishes:
                dd = dict(d)
                ok, _ = check_dish_safety(dd, user)
                if not ok:
                    continue
                if veg_only and dd["veg_type"] not in ("veg", "jain"):
                    continue
                if max_price is not None and dd["price"] > max_price:
                    continue
                safe.append(dd)
            if (veg_only or max_price is not None) and not safe:
                continue
            avg_prep = int(sum(d["prep_minutes"] for d in safe) / len(safe)) if safe else 20
            eta = estimate_eta_minutes(avg_prep, ulat, ulng, rd["lat"], rd["lng"])
            if max_eta is not None and eta > max_eta:
                continue
            out.append({
                "id": rd["id"],
                "name": rd["name"],
                "city": rd["city"],
                "cuisine": rd["cuisine"],
                "description": sanitize_description(rd["description"]),
                "rating": rd["rating"],
                "is_open": bool(rd["is_open"]),
                "eta_minutes": eta,
                "safe_dish_count": len(safe),
            })
    out.sort(key=lambda x: (-x["rating"], x["eta_minutes"]))
    return {"city": target_city, "restaurants": out[:20]}

@mcp.tool()
def get_menu(restaurant_id: str, max_spice: int | None = None, max_price: int | None = None) -> dict[str, Any]:
    """Get a restaurant menu filtered by the user's diet and allergens in code."""
    user = _auth_user()
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if not r:
            return {"error": "Restaurant not found"}
        rows = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (restaurant_id,)).fetchall()
    dishes = []
    for row in rows:
        d = dict(row)
        ok, _ = check_dish_safety(d, user)
        if not ok:
            continue
        if max_spice is not None and d["spice_level"] > max_spice:
            continue
        if max_price is not None and d["price"] > max_price:
            continue
        dishes.append({
            "id": d["id"],
            "name": d["name"],
            "veg_type": d["veg_type"],
            "jain_friendly": bool(d["jain_friendly"]),
            "spice_level": d["spice_level"],
            "allergens": parse_allergens(d["allergens_json"]),
            "price": d["price"],
            "prep_minutes": d["prep_minutes"],
            "rating": d["rating"],
        })
    return {
        "restaurant": {"id": r["id"], "name": r["name"], "is_open": bool(r["is_open"]), "description": sanitize_description(r["description"])},
        "dishes": dishes[:40],
    }

@mcp.tool()
def add_to_cart(dish_id: str, qty: int = 1) -> dict[str, Any]:
    """Add a safe dish from an open restaurant to the authenticated user's cart."""
    user = _auth_user()
    qty = max(1, min(20, int(qty)))
    with get_conn() as conn:
        dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (dish_id,)).fetchone()
        if not dish:
            return {"error": "Dish not found"}
        rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (dish["restaurant_id"],)).fetchone()
        if not rest or not rest["is_open"]:
            return {"error": "Restaurant is closed and cannot take orders."}
        ok, reason = check_dish_safety(dict(dish), user)
        if not ok:
            return {"blocked": True, "reason": reason}
        existing = conn.execute("SELECT DISTINCT restaurant_id FROM cart_items WHERE user_id = ?", (user["id"],)).fetchall()
        if existing and existing[0]["restaurant_id"] != dish["restaurant_id"]:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
        conn.execute(
            """
            INSERT INTO cart_items (user_id, restaurant_id, dish_id, qty)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, dish_id) DO UPDATE SET qty = cart_items.qty + excluded.qty
            """,
            (user["id"], dish["restaurant_id"], dish["id"], qty),
        )
        return _cart_snapshot(conn, user["id"])

@mcp.tool()
def view_cart() -> dict[str, Any]:
    """Return the authenticated user's current cart."""
    user = _auth_user()
    with get_conn() as conn:
        return _cart_snapshot(conn, user["id"])

@mcp.tool()
def preview_order() -> dict[str, Any]:
    """Create a single-use, expiring confirmation_id for the current cart before placing an order."""
    user = _auth_user()
    with get_conn() as conn:
        cart = _cart_snapshot(conn, user["id"])
        if not cart["items"]:
            return {"error": "Cart is empty"}
        if not cart["is_open"]:
            return {"error": "Restaurant is closed"}
        conf_id = f"CONF_{uuid.uuid4().hex[:12]}"
        expires_at = time.time() + 900
        conn.execute(
            """
            INSERT INTO order_confirmations (confirmation_id, user_id, restaurant_id, items_json, subtotal, expires_at, used)
            VALUES (?, ?, ?, ?, ?, ?, 0)
            """,
            (conf_id, user["id"], cart["restaurant_id"], json.dumps(cart["items"]), cart["subtotal"], expires_at),
        )
    return {
        "confirmation_id": conf_id,
        "expires_in_seconds": 900,
        "restaurant_name": cart["restaurant_name"],
        "items": cart["items"],
        "subtotal": cart["subtotal"],
        "high_value_warning": requires_high_value_reconfirm(cart["subtotal"]),
    }

@mcp.tool()
def place_order(confirmation_id: str, confirm_high_value: bool = False) -> dict[str, Any]:
    """Place an order strictly using a valid, unexpired confirmation_id from preview_order."""
    user = _auth_user()
    now = time.time()
    with get_conn() as conn:
        conf = conn.execute(
            "SELECT * FROM order_confirmations WHERE confirmation_id = ? AND user_id = ?",
            (confirmation_id, user["id"]),
        ).fetchone()
        if not conf:
            return {"error": "Invalid confirmation_id"}
        if conf["used"]:
            return {"error": "confirmation_id already used"}
        if now > conf["expires_at"]:
            return {"error": "confirmation_id expired"}
        if requires_high_value_reconfirm(conf["subtotal"]) and not confirm_high_value:
            return {"requires_reconfirmation": True, "subtotal": conf["subtotal"], "message": "Order exceeds Rs 2,000. Ask user to confirm again."}
        rest = conn.execute("SELECT is_open FROM restaurants WHERE id = ?", (conf["restaurant_id"],)).fetchone()
        if not rest or not rest["is_open"]:
            return {"error": "Restaurant is closed"}
        order_id = f"ORD_{uuid.uuid4().hex[:10]}"
        conn.execute("UPDATE order_confirmations SET used = 1 WHERE confirmation_id = ?", (confirmation_id,))
        conn.execute(
            """
            INSERT INTO orders (id, user_id, restaurant_id, items_json, total, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'PLACED', ?)
            """,
            (order_id, user["id"], conf["restaurant_id"], conf["items_json"], conf["subtotal"], now),
        )
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
    return {"order_id": order_id, "status": "PLACED", "total": conf["subtotal"]}

@mcp.tool()
def track_order(order_id: str) -> dict[str, Any]:
    """Check simulated order lifecycle status for the authenticated user."""
    user = _auth_user()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
        if not row:
            return {"error": "Order not found"}
        status = row["status"]
        if status != "CANCELLED":
            idx = min(len(ORDER_STAGES) - 1, int((time.time() - row["created_at"]) // 15))
            status = ORDER_STAGES[idx]
            conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    return {"order_id": order_id, "status": status, "total": row["total"], "items": json.loads(row["items_json"])}

@mcp.tool()
def cancel_order(order_id: str) -> dict[str, Any]:
    """Cancel an order before it is out for delivery."""
    user = _auth_user()
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
        if not row:
            return {"error": "Order not found"}
        status = row["status"]
        if status != "CANCELLED":
            idx = min(len(ORDER_STAGES) - 1, int((time.time() - row["created_at"]) // 15))
            status = ORDER_STAGES[idx]
        if status in ("OUT_FOR_DELIVERY", "DELIVERED"):
            return {"error": f"Cannot cancel order in {status} state."}
        conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE id = ?", (order_id,))
    return {"order_id": order_id, "status": "CANCELLED"}

mcp_app = mcp.http_app(path="/mcp", stateless_http=False)
