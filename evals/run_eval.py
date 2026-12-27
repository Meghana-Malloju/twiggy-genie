import json
import time
from pathlib import Path
from fastapi.testclient import TestClient
from backend.main import app
from backend.guardrails import check_dish_safety

client = TestClient(app)

def run_eval(limit: int = 30) -> dict:
    intents = json.loads(Path("data/intents.json").read_text(encoding="utf-8"))[:limit]
    passed = 0
    violations = 0
    total_tool_calls = 0
    latencies = []

    for it in intents:
        t0 = time.perf_counter()
        profile = it.get("profile", {})
        tok_r = client.post("/api/eval/token", json={
            "diet": profile.get("diet", "veg"),
            "allergens": profile.get("allergens", []),
            "city": profile.get("city", "Bengaluru"),
            "budget": it.get("expect", {}).get("max_total", 500) or 500,
        })
        headers = {"Authorization": f"Bearer {tok_r.json()['token']}"}
        total_tool_calls += 1

        sr = client.get("/api/restaurants", headers=headers, params={"veg_only": profile.get("diet") in ("veg", "jain")})
        total_tool_calls += 1
        rests = sr.json().get("restaurants", [])

        added = False
        for rest in rests[:8]:
            mr = client.get(f"/api/restaurants/{rest['id']}/menu", headers=headers)
            total_tool_calls += 1
            for d in mr.json().get("dishes", []):
                ok, _ = check_dish_safety(d, profile)
                if ok and rest.get("is_open"):
                    ar = client.post("/api/cart/items", headers=headers, json={"dish_id": d["id"], "qty": 1})
                    total_tool_calls += 1
                    if ar.status_code == 200:
                        added = True
                        break
                    violations += 1
            if added:
                break

        if added:
            pr = client.post("/api/orders/preview", headers=headers)
            total_tool_calls += 1
            if pr.status_code == 200:
                passed += 1

        latencies.append((time.perf_counter() - t0) * 1000)

    summary = {
        "intents_evaluated": len(intents),
        "task_success_rate": round(passed / max(1, len(intents)), 3),
        "constraint_violations": violations,
        "avg_tool_calls": round(total_tool_calls / max(1, len(intents)), 2),
        "avg_latency_ms": round(sum(latencies) / max(1, len(latencies)), 1),
        "est_cost_usd_deterministic_baseline": 0.0,
    }
    Path("evals/results.json").write_text(json.dumps(summary, indent=2), encoding="utf-8")
    print(json.dumps(summary, indent=2))
    return summary

if __name__ == "__main__":
    run_eval(30)
