"""D-066 (owner, 08.12.2026): storage of the bot survey and the booking of
a Zoom consultation. Pure database work — no Telegram here.

Business rules behind these functions (DECISION_LOG D-066, D-052, D-053):
- the answers live in the database, so the dialog resumes after a restart;
- the first answer declares the person's interest (CRM) and gives them a
  lead in the central pool, like every bot interest (D-052 / D-057);
- a booked consultation is a consultation request (one open request per
  person, D-053) AND a task in the organizer for the staff:
  «Консультация для пользователя @nickname», date and time.
"""

from datetime import date, datetime, time, timezone
from typing import Optional

from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from app.bot import survey
from app.bot.services import record_menu_intent, request_consultation
from app.models.content import SchedulerTask
from app.models.identity import BotSurvey, TelegramAccount, User


async def get_survey(session: AsyncSession, user_id: int) -> Optional[BotSurvey]:
    return await session.scalar(
        select(BotSurvey).where(BotSurvey.user_id == user_id)
    )


async def start_survey(session: AsyncSession, user_id: int) -> BotSurvey:
    """The person's survey row — found or created at the first question."""
    row = await get_survey(session, user_id)
    if row is None:
        # The person's row is locked first: two near-simultaneous starts
        # wait for each other (the unique user_id would reject the second).
        await session.execute(
            select(User.id).where(User.id == user_id).with_for_update()
        )
        row = await get_survey(session, user_id)
        if row is None:
            row = BotSurvey(user_id=user_id, step=survey.FIRST, answers={})
            session.add(row)
            await session.commit()
            await session.refresh(row)
    return row


async def save_picks(
    session: AsyncSession,
    row: BotSurvey,
    step: str,
    picks: list[str],
    done: bool = True,
) -> BotSurvey:
    """Store the picks of one question; when ``done``, move to the next
    unanswered one. ``picks`` are option codes; an empty list only clears a
    multi-select answer (the question is then asked again). A multi-select
    answer is saved with ``done=False`` after every pick — the question is
    left only through «Далее» (``move_on``)."""
    answers = dict(row.answers or {})
    if step == survey.FIRST and answers.get(survey.FIRST) != picks:
        # Another value chosen («На главную», then another answer): the
        # questions of the old branch were answered for it — they do not
        # apply to the new one. The D-075 onboarding markers (language,
        # country) survive: the person is never asked them again.
        answers = {
            key: answers[key]
            for key in (survey.LANGUAGE_STEP, survey.COUNTRY_STEP)
            if key in answers
        }
    if picks:
        answers[step] = picks
    else:
        answers.pop(step, None)
    # A NEW dictionary is assigned: SQLAlchemy does not notice a change
    # made inside the JSON value it already loaded.
    row.answers = answers
    if done and row.step != survey.RESULT:
        row.step = survey.next_step(answers)
    await session.commit()
    await session.refresh(row)
    return row


async def move_on(session: AsyncSession, row: BotSurvey) -> BotSurvey:
    """«Далее» on a multi-select question with a valid selection: the
    answer is final and the survey moves to the next unanswered question."""
    answers = dict(row.answers or {})
    step = survey.STEPS.get(row.step)
    if step is not None and step.multi:
        if survey.pick_error(step, answers.get(row.step) or []):
            return row
        row.step = survey.next_step(answers)
        await session.commit()
        await session.refresh(row)
    return row


async def complete(session: AsyncSession, row: BotSurvey) -> BotSurvey:
    row.step = survey.RESULT
    row.completed_at = datetime.now(timezone.utc)
    await session.commit()
    await session.refresh(row)
    return row


async def go_first(session: AsyncSession, row: BotSurvey) -> BotSurvey:
    """«На главную»: back to the first question; the answers are kept —
    the same first answer returns the person to where they were, another
    one starts the other branch."""
    row.step = survey.FIRST
    await session.commit()
    await session.refresh(row)
    return row


async def go_back(session: AsyncSession, row: BotSurvey) -> BotSurvey:
    """«Назад»: to the previous question; the answers are kept, so the
    question shows the earlier pick (a multi-select one — with ticks) and
    a new answer replaces it."""
    target = survey.previous_step(row.step, dict(row.answers or {}))
    if target is None:
        return row
    row.step = target
    await session.commit()
    await session.refresh(row)
    return row


async def mark_channel_opened(session: AsyncSession, row: BotSurvey) -> None:
    """D-068: the person pressed «Изучить подробности». The first press is
    stored (a later one does not move the date)."""
    if row.channel_opened_at is None:
        row.channel_opened_at = datetime.now(timezone.utc)
        await session.commit()


async def declare_branch_interest(
    session: AsyncSession, user_id: int, value_code: str
) -> None:
    """The first answer is a self-declared interest (source='bot') plus a
    central-pool lead (D-052 / D-057), exactly like the old menu buttons."""
    await record_menu_intent(session, user_id, survey.branch_intent(value_code))
    await session.commit()


async def book_consultation(
    session: AsyncSession,
    user_id: int,
    day: date,
    clock: time,
    utc_offset: int,
) -> int:
    """Record a booked Zoom consultation; returns the organizer task id.

    The time is the CLIENT's local time (the owner's decision of
    08.12.2026: the client chooses the time zone); the organizer task
    carries that time and the offset in its note. A person without an open
    consultation request gets one (``request_consultation``: the row lock,
    the central-pool lead, the acknowledgement — D-052 / D-053); an
    existing open request is left as it is. Either way the staff gets the
    task. Errors are raised to the caller (the handler rolls back)."""
    user = await session.get(User, user_id)
    if user is None:
        raise ValueError("user not found")
    consultation, created = await request_consultation(session, user_id)
    if created is not None:
        # A new request: the chosen moment is stored with it (the rules
        # allow the date of a consultation record to be set).
        consultation.consultation_date = datetime.combine(day, clock)
        consultation.summary = (
            f"Zoom consultation {day.isoformat()} {clock:%H:%M} (UTC{utc_offset:+d})"
        )
    account = await session.scalar(
        select(TelegramAccount).where(TelegramAccount.user_id == user_id)
    )
    survey_row = await get_survey(session, user_id)
    task = SchedulerTask(
        title=survey.consultation_title(
            user.locale, account.username if account else None, user_id
        ),
        note=_task_note(user, account, survey_row, day, clock, utc_offset),
        task_date=day,
        task_time=clock,
        created_by=None,  # the bot is not a user
    )
    session.add(task)
    await session.commit()
    return task.id


def _task_note(
    user: User,
    account: Optional[TelegramAccount],
    survey_row: Optional[BotSurvey],
    day: date,
    clock: time,
    utc_offset: int,
) -> str:
    """What the employee needs to know before the call (owner's request
    09.12.2026: the organizer must show the client, the date and the time).
    Written in Russian for the staff whatever language the client used:
    the moment in the client's time, who the client is and the answers to
    the survey under the Russian names of the questions."""
    lines = [
        f"Zoom-консультация {day:%d.%m.%Y} {clock:%H:%M} "
        f"(время клиента, UTC{utc_offset:+d})."
    ]
    who = user.display_name or user.email
    if account is not None and account.username:
        who = f"{who} (@{account.username})"
    lines.append(f"Клиент: {who}.")
    answers = dict(survey_row.answers or {}) if survey_row is not None else {}
    answered = survey.answers_ru(answers)
    if answered:
        lines.append("Ответы на опрос:")
    for title, names in answered:
        lines.append(f"— {title}: {names}.")
    return "\n".join(lines)
