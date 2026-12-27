# Twiggy Genie (AccioJob India AI Open — Round 2)

Order food from any MCP-capable assistant or from Twiggy Genie's web UI with code-enforced diet, allergen, budget, prompt-injection, and confirmation guardrails.

## Architecture
- Commerce API (`backend/api.py`): FastAPI + SQLite WAL seeded with 120 restaurants and 3,000 dishes (`data/twiggy.db`). Supports signup/login, `POST /api/eval/token`, search/ETA filters, carts, order lifecycle simulation (`PLACED -> ACCEPTED -> PREPARING -> OUT_FOR_DELIVERY -> DELIVERED`), and single-use expiring `confirmation_id` previews.
- MCP Server (`backend/mcp_server.py`): FastMCP Streamable HTTP server mounted at `/mcp`, authenticated per user via `Authorization: Bearer <token>`, exposing `search_restaurants`, `get_menu`, `add_to_cart`, `view_cart`, `preview_order`, `place_order`, `track_order`, and `cancel_order`.
- Genie Web App (`app.py`): Streamlit UI with Gemini tool-calling, live cart sidebar, order status tracker, and visible tool-call trace.

## Getting a Test Token
    Invoke-RestMethod -Method Post -Uri [http://127.0.0.1:8000/api/eval/token](http://127.0.0.1:8000/api/eval/token) -ContentType "application/json" -Body '{"diet":"veg","allergens":["peanut"],"city":"Bengaluru","budget":500}'

## Run Locally
    python -m backend.seed
    python -m uvicorn backend.main:app --host 127.0.0.1 --port 8000
    # In a second terminal:
    python -m streamlit run app.py

## Evals & Tests
    python -m pytest -q
    python -m evals.run_eval

See `evals/results.json` for the latest reproducible run.

## AI Judgment (Round 3 Notes)
- Where AI helped: Rapidly scaffolded FastAPI/FastMCP wiring, SQLite schema, and Streamlit tool-call trace UI.
- What broke / trade-offs: PowerShell 5.1 rejects raw Python pastes; `uvicorn` global vs `.venv` mismatch caused `ModuleNotFoundError: No module named 'fastmcp'`; mounting MCP at `""` shadowed `/`.
- How we fixed it: Wrote files via `Set-Content`, enforced `python -m uvicorn`, and moved safety/allergen/confirmation checks into deterministic backend code rather than relying on prompts alone.
