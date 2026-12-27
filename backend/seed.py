import json
from pathlib import Path
from backend.db import get_conn, init_db

DATA_DIR = Path(__file__).resolve().parent.parent / "data"

def seed() -> None:
    init_db()
    restaurants = json.loads((DATA_DIR / "restaurants.json").read_text(encoding="utf-8"))
    dishes = json.loads((DATA_DIR / "dishes.json").read_text(encoding="utf-8"))

    with get_conn() as conn:
        for r in restaurants:
            conn.execute(
                """
                INSERT OR REPLACE INTO restaurants
                (id, name, city, cuisine, description, lat, lng, rating, open_hours, is_open, price_band)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    r["id"], r["name"], r["city"], r["cuisine"], r["description"],
                    r["lat"], r["lng"], r["rating"], r["open_hours"],
                    1 if r["is_open"] else 0, r["price_band"],
                ),
            )
        for d in dishes:
            conn.execute(
                """
                INSERT OR REPLACE INTO dishes
                (id, restaurant_id, name, veg_type, jain_friendly, spice_level, allergens_json, price, prep_minutes, rating)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    d["id"], d["restaurant_id"], d["name"], d["veg_type"],
                    1 if d["jain_friendly"] else 0, d["spice_level"],
                    json.dumps(d.get("allergens", [])), d["price"], d["prep_minutes"], d["rating"],
                ),
            )
    print(f"Seeded {len(restaurants)} restaurants and {len(dishes)} dishes.")

if __name__ == "__main__":
    seed()
