"""Migration smoke test: alembic upgrade head -> downgrade base -> upgrade head.

Runs the real Alembic chain against an ephemeral SQLite database (temp dir,
writable for both host runs and the non-root container user in api-test)
to catch drift between models and migrations early (review #1, P1). The
PostgreSQL path of the same chain is verified manually via
``docker compose run --rm -e DATABASE_URL=postgresql+asyncpg://tgi:tgi@db:5432/tgi api alembic upgrade head``
until a CI job runs it (see DECISION_LOG tech checklist).
"""

import os
import subprocess
import sys
import tempfile
from pathlib import Path

BACKEND_DIR = Path(__file__).resolve().parents[1]


def _run_alembic(database_url: str, *args: str) -> None:
    env = {**os.environ, "DATABASE_URL": database_url}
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
    # Ephemeral DB dedicated to this test; temp dir works everywhere
    # (repo checkout on the host, read-only-ish /app in the dev container).
    with tempfile.TemporaryDirectory(prefix="tgi_mig_smoke_") as tmp:
        # as_posix: sqlite URLs need forward slashes on Windows hosts.
        database_url = f"sqlite+aiosqlite:///{Path(tmp).as_posix()}/mig_smoke.db"
        _run_alembic(database_url, "upgrade", "head")
        _run_alembic(database_url, "downgrade", "base")
        _run_alembic(database_url, "upgrade", "head")


def test_touch_events_metadata_index_matches_migration_0008() -> None:
    """Index-name drift guard (review MVP-005a, QA D1): metadata.create_all
    on sqlite must produce the same named index as migration 0008
    (``ix_touch_events_telegram_user``) — ``index=True`` on the column
    would auto-generate a different name and drift from the migration."""
    import sqlalchemy as sa

    from app.models import Base

    engine = sa.create_engine("sqlite:///:memory:")
    try:
        Base.metadata.create_all(engine)
        inspector = sa.inspect(engine)
        names = {idx["name"] for idx in inspector.get_indexes("touch_events")}
    finally:
        engine.dispose()
    assert "ix_touch_events_telegram_user" in names
