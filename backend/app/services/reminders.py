"""Owner organizer reminders (D-037 mechanism, second application D-038).

A generic one-per-day reminder task assigned to the OWNER ROLE: dashboards
and analytics endpoints call ``ensure_owner_task_once`` when their data
shows an actionable deviation. Tasks are best-effort UI sugar — callers
wrap the call so a reminder failure never breaks the response.

Dedupe: at most ONE task per marker per day; even a done task blocks
re-creation. The day's set is frozen by the first fetch that created the
task (later fetches with different data only see the dedupe)."""

from datetime import date
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.models.content import SchedulerTask

MARKER_OWNER_ROLE = "owner"


async def ensure_owner_task_once(
    session: AsyncSession,
    *,
    marker: str,
    title: str,
    note: str,
    actor_id: Optional[int],
    today: Optional[date] = None,
) -> Optional[SchedulerTask]:
    """Create a task for TODAY assigned to the owner role unless a task
    with the same marker already exists today (done ones block too).
    Returns the created task or None."""
    today = today or date.today()
    exists = await session.scalar(
        select(SchedulerTask.id).where(
            SchedulerTask.task_date == today,
            SchedulerTask.assignee_role_code == MARKER_OWNER_ROLE,
            SchedulerTask.note.like(f"%{marker}%"),
        )
    )
    if exists is not None:
        return None
    task = SchedulerTask(
        title=title[:200],
        note=f"{marker} | {note}",
        task_date=today,
        assignee_role_code=MARKER_OWNER_ROLE,
        created_by=actor_id,
    )
    session.add(task)
    await session.commit()
    return task
