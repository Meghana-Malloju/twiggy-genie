from contextlib import asynccontextmanager
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from backend.api import router as api_router
from backend.db import init_db
from backend.mcp_server import mcp_app
from backend.seed import seed

@asynccontextmanager
async def lifespan(app: FastAPI):
    init_db()
    seed()
    async with mcp_app.lifespan(app):
        yield

app = FastAPI(title="Twiggy Genie Commerce & MCP", lifespan=lifespan)
app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

@app.get("/health")
def health():
    return {"status": "ok"}

app.include_router(api_router)
app.mount("", mcp_app)
