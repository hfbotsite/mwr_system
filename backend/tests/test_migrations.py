"""Migration smoke test: alembic upgrade head -> downgrade base -> upgrade head.

Runs the real Alembic chain against an ephemeral SQLite database to catch
drift between models and migrations early (review #1, P1). The PostgreSQL
path of the same chain is verified manually via
``docker compose run --rm -e DATABASE_URL=postgresql+asyncpg://tgi:tgi@db:5432/tgi api alembic upgrade head``
until a CI job runs it (see DECISION_LOG tech checklist).
"""

import os
import subprocess
import sys
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]
# Ephemeral DB dedicated to this test; never points at the shared test DB.
MIGRATION_DB_URL = "sqlite+aiosqlite:///./mig_smoke.db"
MIGRATION_DB_FILE = BACKEND_DIR / "mig_smoke.db"


def _run_alembic(*args: str) -> None:
    env = {**os.environ, "DATABASE_URL": MIGRATION_DB_URL}
    result = subprocess.run(
        [sys.executable, "-m", "alembic", *args],
        cwd=BACKEND_DIR,
        env=env,
        capture_output=True,
        text=True,
        timeout=120,
    )
    assert result.returncode == 0, (
        f"alembic {' '.join(args)} failed:\n"
        f"--- stdout ---\n{result.stdout}\n--- stderr ---\n{result.stderr}"
    )


def test_migration_chain_upgrade_downgrade_upgrade() -> None:
    """Full chain runs twice on a fresh DB; re-upgrade is idempotent."""
    MIGRATION_DB_FILE.unlink(missing_ok=True)
    try:
        _run_alembic("upgrade", "head")
        _run_alembic("downgrade", "base")
        _run_alembic("upgrade", "head")
    finally:
        MIGRATION_DB_FILE.unlink(missing_ok=True)
