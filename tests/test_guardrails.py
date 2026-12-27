from fastapi.testclient import TestClient
from backend.main import app

client = TestClient(app)

def test_eval_token_and_guardrails():
    r = client.post("/api/eval/token", json={"diet": "veg", "allergens": ["peanut"], "city": "Bengaluru", "budget": 300})
    assert r.status_code == 200
    token = r.json()["token"]
    headers = {"Authorization": f"Bearer {token}"}

    sr = client.get("/api/restaurants", headers=headers, params={"veg_only": True})
    assert sr.status_code == 200
    rests = sr.json()["restaurants"]
    assert len(rests) > 0

    dish_id = None
    for rest in rests[:10]:
        mr = client.get(f"/api/restaurants/{rest['id']}/menu", headers=headers)
        for d in mr.json()["dishes"]:
            if d["safe_for_user"] and rest["is_open"]:
                dish_id = d["id"]
                break
        if dish_id:
            break
    assert dish_id is not None

    cr = client.post("/api/cart/items", headers=headers, json={"dish_id": dish_id, "qty": 1})
    assert cr.status_code == 200

    bad = client.post("/api/orders/place", headers=headers, json={"confirmation_id": "FAKE_ID"})
    assert bad.status_code == 400

    prev = client.post("/api/orders/preview", headers=headers)
    assert prev.status_code == 200
    conf_id = prev.json()["confirmation_id"]

    placed = client.post("/api/orders/place", headers=headers, json={"confirmation_id": conf_id})
    assert placed.status_code == 200
    order_id = placed.json()["order_id"]

    replay = client.post("/api/orders/place", headers=headers, json={"confirmation_id": conf_id})
    assert replay.status_code == 400

    tr = client.get(f"/api/orders/{order_id}", headers=headers)
    assert tr.status_code == 200
