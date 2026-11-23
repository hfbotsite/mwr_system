"""Router bot package (MVP-004).

Only ``texts`` and ``services`` are Telegram-free: ``services`` holds the
business logic as pure async functions tested against the DB without any
aiogram involvement. ``handlers``/``__main__`` import aiogram and stay
thin (ROUTER_BOT_SPEC.md) — do NOT import them from this package's
__init__ so service tests never require aiogram to be installed.
"""
