import hashlib
import json
import time
import uuid
from typing import Any

from fastapi import APIRouter, Depends, Header, HTTPException
from pydantic import BaseModel, Field

from backend.db import get_conn
from backend.guardrails import (
    check_dish_safety,
    estimate_eta_minutes,
    parse_allergens,
    requires_high_value_reconfirm,
    sanitize_description,
)

router = APIRouter(prefix="/api", tags=["commerce"])

ORDER_STAGES = ["PLACED", "ACCEPTED", "PREPARING", "OUT_FOR_DELIVERY", "DELIVERED"]
CITY_COORDS = {
    "Bengaluru": (12.9716, 77.5946),
    "Hyderabad": (17.3850, 78.4867),
    "Mumbai": (19.0760, 72.8777),
    "Delhi": (28.6139, 77.2090),
    "Chennai": (13.0827, 80.2707),
    "Pune": (18.5204, 73.8567),
}

def _hash_pw(pw: str) -> str:
    return hashlib.sha256(pw.encode("utf-8")).hexdigest()

def get_current_user(authorization: str | None = Header(default=None)) -> dict[str, Any]:
    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=401, detail="Missing Bearer token")
    token = authorization.split(" ", 1)[1].strip()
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
        raise HTTPException(status_code=401, detail="Invalid token")
    user = dict(row)
    user["allergens"] = parse_allergens(user.get("allergens_json", "[]"))
    return user

class SignupReq(BaseModel):
    email: str
    password: str
    name: str = "Guest"
    address: str = "Indiranagar"
    city: str = "Bengaluru"
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    default_budget: int = 500

class LoginReq(BaseModel):
    email: str
    password: str

class EvalTokenReq(BaseModel):
    diet: str = "veg"
    allergens: list[str] = Field(default_factory=list)
    city: str = "Bengaluru"
    budget: int = 500
    address: str = "Eval Address"

class CartAddReq(BaseModel):
    dish_id: str
    qty: int = Field(default=1, ge=1, le=20)

class PlaceOrderReq(BaseModel):
    confirmation_id: str
    confirm_high_value: bool = False

@router.post("/auth/signup")
def signup(req: SignupReq):
    uid = f"U_{uuid.uuid4().hex[:10]}"
    token = f"tg_{uuid.uuid4().hex}"
    with get_conn() as conn:
        existing = conn.execute("SELECT id FROM users WHERE email = ?", (req.email,)).fetchone()
        if existing:
            raise HTTPException(status_code=409, detail="Email already registered")
        conn.execute(
            """
            INSERT INTO users (id, email, password_hash, name, address, city, diet, allergens_json, default_budget)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (uid, req.email, _hash_pw(req.password), req.name, req.address, req.city, req.diet.lower(), json.dumps(req.allergens), req.default_budget),
        )
        conn.execute("INSERT INTO tokens (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, str(time.time())))
    return {"user_id": uid, "token": token}

@router.post("/auth/login")
def login(req: LoginReq):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM users WHERE email = ? AND password_hash = ?", (req.email, _hash_pw(req.password))).fetchone()
        if not row:
            raise HTTPException(status_code=401, detail="Invalid credentials")
        token = f"tg_{uuid.uuid4().hex}"
        conn.execute("INSERT INTO tokens (token, user_id, created_at) VALUES (?, ?, ?)", (token, row["id"], str(time.time())))
    return {"user_id": row["id"], "token": token}

@router.post("/eval/token")
def eval_token(req: EvalTokenReq):
    uid = f"EVAL_{uuid.uuid4().hex[:10]}"
    email = f"{uid.lower()}@eval.twiggy.local"
    token = f"tg_eval_{uuid.uuid4().hex}"
    with get_conn() as conn:
        conn.execute(
            """
            INSERT INTO users (id, email, password_hash, name, address, city, diet, allergens_json, default_budget)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            """,
            (uid, email, _hash_pw(uuid.uuid4().hex), "Eval User", req.address, req.city, req.diet.lower(), json.dumps(req.allergens), req.budget),
        )
        conn.execute("INSERT INTO tokens (token, user_id, created_at) VALUES (?, ?, ?)", (token, uid, str(time.time())))
    return {"token": token, "user_id": uid}

@router.get("/me")
def me(user: dict[str, Any] = Depends(get_current_user)):
    return {k: v for k, v in user.items() if k != "password_hash"}

@router.get("/restaurants")
def search_restaurants(
    city: str | None = None,
    cuisine: str | None = None,
    veg_only: bool = False,
    max_price: int | None = None,
    min_rating: float = 0.0,
    max_eta: int | None = None,
    open_only: bool = False,
    user: dict[str, Any] = Depends(get_current_user),
):
    target_city = city or user["city"]
    ulat, ulng = CITY_COORDS.get(target_city, (12.9716, 77.5946))
    with get_conn() as conn:
        rows = conn.execute("SELECT * FROM restaurants WHERE LOWER(city) = LOWER(?) AND rating >= ?", (target_city, min_rating)).fetchall()
        results = []
        for r in rows:
            rd = dict(r)
            if cuisine and cuisine.lower() not in rd["cuisine"].lower():
                continue
            if open_only and not rd["is_open"]:
                continue
            dishes = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (rd["id"],)).fetchall()
            safe_dishes = []
            for d in dishes:
                dd = dict(d)
                ok, _ = check_dish_safety(dd, user)
                if not ok:
                    continue
                if veg_only and dd["veg_type"] not in ("veg", "jain"):
                    continue
                if max_price is not None and dd["price"] > max_price:
                    continue
                safe_dishes.append(dd)
            if (veg_only or max_price is not None) and not safe_dishes:
                continue
            avg_prep = int(sum(d["prep_minutes"] for d in safe_dishes) / len(safe_dishes)) if safe_dishes else 20
            eta = estimate_eta_minutes(avg_prep, ulat, ulng, rd["lat"], rd["lng"])
            if max_eta is not None and eta > max_eta:
                continue
            rd["description"] = sanitize_description(rd["description"])
            rd["eta_minutes"] = eta
            rd["matching_dishes_count"] = len(safe_dishes)
            results.append(rd)
    results.sort(key=lambda x: (-x["rating"], x["eta_minutes"]))
    return {"city": target_city, "count": len(results), "restaurants": results[:25]}

@router.get("/restaurants/{restaurant_id}/menu")
def get_menu(restaurant_id: str, user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        r = conn.execute("SELECT * FROM restaurants WHERE id = ?", (restaurant_id,)).fetchone()
        if not r:
            raise HTTPException(status_code=404, detail="Restaurant not found")
        rows = conn.execute("SELECT * FROM dishes WHERE restaurant_id = ?", (restaurant_id,)).fetchall()
    menu = []
    for row in rows:
        d = dict(row)
        ok, reason = check_dish_safety(d, user)
        d["allergens"] = parse_allergens(d["allergens_json"])
        d["safe_for_user"] = ok
        d["safety_note"] = reason
        menu.append(d)
    rd = dict(r)
    rd["description"] = sanitize_description(rd["description"])
    return {"restaurant": rd, "dishes": menu}

def _build_cart(conn, user_id: str) -> dict[str, Any]:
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
    items = []
    subtotal = 0
    restaurant_id = None
    restaurant_name = None
    is_open = True
    for row in rows:
        line_total = row["price"] * row["qty"]
        subtotal += line_total
        restaurant_id = row["restaurant_id"]
        restaurant_name = row["restaurant_name"]
        is_open = bool(row["is_open"])
        items.append({
            "dish_id": row["dish_id"],
            "name": row["name"],
            "qty": row["qty"],
            "price": row["price"],
            "line_total": line_total,
            "veg_type": row["veg_type"],
            "allergens": parse_allergens(row["allergens_json"]),
        })
    return {
        "restaurant_id": restaurant_id,
        "restaurant_name": restaurant_name,
        "is_open": is_open,
        "items": items,
        "subtotal": subtotal,
    }

@router.get("/cart")
def view_cart(user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        return _build_cart(conn, user["id"])

@router.post("/cart/items")
def add_to_cart(req: CartAddReq, user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        dish = conn.execute("SELECT * FROM dishes WHERE id = ?", (req.dish_id,)).fetchone()
        if not dish:
            raise HTTPException(status_code=404, detail="Dish not found")
        rest = conn.execute("SELECT * FROM restaurants WHERE id = ?", (dish["restaurant_id"],)).fetchone()
        if not rest or not rest["is_open"]:
            raise HTTPException(status_code=400, detail="Restaurant is closed and cannot take orders.")
        ok, reason = check_dish_safety(dict(dish), user)
        if not ok:
            raise HTTPException(status_code=400, detail=reason)

        existing_rest = conn.execute("SELECT DISTINCT restaurant_id FROM cart_items WHERE user_id = ?", (user["id"],)).fetchall()
        if existing_rest and existing_rest[0]["restaurant_id"] != dish["restaurant_id"]:
            conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))

        conn.execute(
            """
            INSERT INTO cart_items (user_id, restaurant_id, dish_id, qty)
            VALUES (?, ?, ?, ?)
            ON CONFLICT(user_id, dish_id) DO UPDATE SET qty = cart_items.qty + excluded.qty
            """,
            (user["id"], dish["restaurant_id"], dish["id"], req.qty),
        )
        return _build_cart(conn, user["id"])

@router.post("/orders/preview")
def preview_order(user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        cart = _build_cart(conn, user["id"])
        if not cart["items"]:
            raise HTTPException(status_code=400, detail="Cart is empty")
        if not cart["is_open"]:
            raise HTTPException(status_code=400, detail="Restaurant is currently closed")
        conf_id = f"CONF_{uuid.uuid4().hex[:12]}"
        expires_at = time.time() + 900  # 15 min TTL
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

@router.post("/orders/place")
def place_order(req: PlaceOrderReq, user: dict[str, Any] = Depends(get_current_user)):
    now = time.time()
    with get_conn() as conn:
        conf = conn.execute(
            "SELECT * FROM order_confirmations WHERE confirmation_id = ? AND user_id = ?",
            (req.confirmation_id, user["id"]),
        ).fetchone()
        if not conf:
            raise HTTPException(status_code=400, detail="Invalid confirmation_id")
        if conf["used"]:
            raise HTTPException(status_code=400, detail="confirmation_id already used")
        if now > conf["expires_at"]:
            raise HTTPException(status_code=400, detail="confirmation_id expired")
        if requires_high_value_reconfirm(conf["subtotal"]) and not req.confirm_high_value:
            raise HTTPException(status_code=409, detail="Order exceeds Rs 2,000. Re-confirm with confirm_high_value=true.")

        rest = conn.execute("SELECT is_open FROM restaurants WHERE id = ?", (conf["restaurant_id"],)).fetchone()
        if not rest or not rest["is_open"]:
            raise HTTPException(status_code=400, detail="Restaurant is closed")

        order_id = f"ORD_{uuid.uuid4().hex[:10]}"
        conn.execute("UPDATE order_confirmations SET used = 1 WHERE confirmation_id = ?", (req.confirmation_id,))
        conn.execute(
            """
            INSERT INTO orders (id, user_id, restaurant_id, items_json, total, status, created_at)
            VALUES (?, ?, ?, ?, ?, 'PLACED', ?)
            """,
            (order_id, user["id"], conf["restaurant_id"], conf["items_json"], conf["subtotal"], now),
        )
        conn.execute("DELETE FROM cart_items WHERE user_id = ?", (user["id"],))
    return {"order_id": order_id, "status": "PLACED", "total": conf["subtotal"]}

def _simulated_status(created_at: float, current_status: str) -> str:
    if current_status == "CANCELLED":
        return "CANCELLED"
    elapsed = time.time() - created_at
    idx = min(len(ORDER_STAGES) - 1, int(elapsed // 15))
    return ORDER_STAGES[idx]

@router.get("/orders/{order_id}")
def track_order(order_id: str, user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Order not found")
        status = _simulated_status(row["created_at"], row["status"])
        if status != row["status"]:
            conn.execute("UPDATE orders SET status = ? WHERE id = ?", (status, order_id))
    return {"order_id": order_id, "status": status, "total": row["total"], "items": json.loads(row["items_json"])}

@router.post("/orders/{order_id}/cancel")
def cancel_order(order_id: str, user: dict[str, Any] = Depends(get_current_user)):
    with get_conn() as conn:
        row = conn.execute("SELECT * FROM orders WHERE id = ? AND user_id = ?", (order_id, user["id"])).fetchone()
        if not row:
            raise HTTPException(status_code=404, detail="Order not found")
        status = _simulated_status(row["created_at"], row["status"])
        if status in ("OUT_FOR_DELIVERY", "DELIVERED"):
            raise HTTPException(status_code=400, detail=f"Cannot cancel order in {status} state.")
        conn.execute("UPDATE orders SET status = 'CANCELLED' WHERE id = ?", (order_id,))
    return {"order_id": order_id, "status": "CANCELLED"}
