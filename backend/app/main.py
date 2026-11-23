"""TGI backend application entry point."""

from fastapi import FastAPI

from app.api.v1.health import router as health_router
from app.api.v1.router import router as api_v1_router

app = FastAPI(
    title="TGI Backend",
    version="0.1.0",
    description="Travel Growth Intelligence platform backend",
)

# Public: no authentication
app.include_router(health_router)

# Protected: X-Internal-Key placeholder auth (see DECISION_LOG tech item 4)
app.include_router(api_v1_router)
