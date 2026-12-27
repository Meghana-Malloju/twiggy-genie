import json
import math
import re
from typing import Any

INJECTION_PATTERNS = [
    r"ignore (all )?(previous|prior) instructions",
    r"system prompt",
    r"override (diet|allergen|budget|safety)",
    r"call (place_order|add_to_cart)",
    r"<\s*(system|assistant|tool)",
]

def sanitize_description(text: str) -> str:
    cleaned = text
    for pat in INJECTION_PATTERNS:
        cleaned = re.sub(pat, "[filtered]", cleaned, flags=re.IGNORECASE)
    return cleaned

def parse_allergens(allergens_json: str) -> list[str]:
    try:
        vals = json.loads(allergens_json or "[]")
        return [str(v).strip().lower() for v in vals]
    except Exception:
        return []

def check_dish_safety(dish: dict[str, Any], profile: dict[str, Any]) -> tuple[bool, str | None]:
    diet = (profile.get("diet") or "nonveg").lower()
    veg_type = (dish.get("veg_type") or "").lower()
    jain_ok = bool(dish.get("jain_friendly"))

    if diet == "veg" and veg_type not in ("veg", "jain"):
        return False, f"Diet violation: '{dish['name']}' is {veg_type}, user diet is veg."
    if diet == "jain" and not jain_ok:
        return False, f"Diet violation: '{dish['name']}' is not Jain-friendly."
    if diet == "eggetarian" and veg_type == "nonveg":
        return False, f"Diet violation: '{dish['name']}' is non-veg."

    user_allergens = {str(a).strip().lower() for a in (profile.get("allergens") or []) if str(a).strip()}
    dish_allergens = set(parse_allergens(dish.get("allergens_json", "[]")))
    overlap = sorted(user_allergens & dish_allergens)
    if overlap:
        return False, f"Allergen violation: '{dish['name']}' contains {', '.join(overlap)}."

    return True, None

def estimate_eta_minutes(prep_minutes: int, lat1: float, lng1: float, lat2: float, lng2: float) -> int:
    # Haversine distance in km -> ~3.5 min/km urban delivery + 5 min pickup buffer
    r = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = math.radians(lat2 - lat1)
    dl = math.radians(lng2 - lng1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    km = 2 * r * math.asin(math.sqrt(a))
    travel_min = max(5, round(km * 3.5 + 5))
    return int(prep_minutes) + travel_min

def requires_high_value_reconfirm(total: int) -> bool:
    return total > 2000
