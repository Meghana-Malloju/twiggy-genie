# ARCHITECTURE.md — Twiggy Genie

    [Claude / ChatGPT / MCP Inspector] --Bearer token--> /mcp (FastMCP Streamable HTTP)
                                                                |
    [Streamlit Genie UI (app.py)] -------Bearer token--> /api/* (FastAPI Router)
                                                                |
                                                  [backend/guardrails.py]
                                                                |
                                                  [SQLite WAL: data/twiggy.db]

## Key Invariants
1. Per-user isolation: Every REST route and MCP tool resolves `user_id` from the request `Authorization: Bearer` token.
2. Code-enforced safety: `check_dish_safety()` blocks diet/allergen violations inside `add_to_cart`; `sanitize_description()` strips prompt-injection patterns before LLM exposure.
3. Two-phase checkout: `place_order` requires a user-owned, unused, non-expired `confirmation_id` from `preview_order`, plus explicit `confirm_high_value=true` above Rs 2,000.
4. Closed-restaurant guard: Closed restaurants cannot accept cart additions or order placement.
