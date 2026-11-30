"""Demo data for the local UI-review deployment (NOT for production).

Idempotent: safe to re-run. Creates a team, staff users with roles, a
Telegram channel, content items (one with an uploaded stub photo) and a
pending publication — so the admin pages have something to show. Run inside
the api container; talks to the local API with the service key from the
environment.
"""

import os
import sys

import httpx

BASE = "http://127.0.0.1:8000/api/v1"
INTERNAL = {"X-Internal-Key": os.environ["INTERNAL_API_KEY"]}
# Minimal JPEG: valid magic bytes for the sniff check; content is a stub.
JPEG = b"\xff\xd8\xff\xe0" + b"\x00" * 256 + b"\xff\xd9"

OWNER = ("owner@example.com", "wti-review-2026")

USERS = [
    ("tm@example.com", ["team_manager"], "Мария Петрова (TM)"),
    ("cm@example.com", ["content_manager"], "Дмитрий Смирнов (CM)"),
    ("partner@example.com", ["partner"], "Анна Иванова (Partner)"),
]
TEAM_NAME = "Demo Team WTI"
CHANNEL_CODE = "telegram_ru_demo"
GEO_USERS = [
    ("anna-de@example.com", "Anna Schmidt", "DE", ["partner"]),
    ("karl-de@example.com", "Karl Müller", "DE", ["partner"]),
    ("ivan-ru@example.com", "Иван Соколов", "RU", ["partner"]),
    ("olga-kz@example.com", "Ольга Жанова", "KZ", ["partner"]),
    ("li-cn@example.com", "Li Wei", "CN", ["partner"]),
    ("ays-tr@example.com", "Ayşe Yılmaz", "TR", ["partner"]),
]
ITEMS = [
    ("Обзор направлений сезона",
     "RU-тексты постов: путешествия, направления, отели — материал "
     "независимого дистрибьютора MWR Life."),
    ("Курорты Турции: гид по выбору",
     "Пляжи, отели и экскурсии для отдыха всей семьёй. "
     "Публикация независимого дистрибьютора MWR Life."),
    ("Как спланировать отпуск заранее",
     "Пошаговый план подготовки к путешествию: визы, отели, маршрут. "
     "От независимого дистрибьютора MWR Life."),
]


def main() -> int:
    c = httpx.Client(base_url=BASE, timeout=30)

    token = c.post(
        "/auth/login", json={"email": OWNER[0], "password": OWNER[1]}
    ).json()["access_token"]
    auth = {"Authorization": f"Bearer {token}"}

    def ok(resp, what, codes=(200, 201)):
        if resp.status_code in codes:
            print("ok    " + what)
            return resp.json()
        if resp.status_code == 409:
            print("skip  " + what + " (already exists)")
            return None
        print("FAIL  " + what + ": " + str(resp.status_code) + " " + resp.text[:200])
        sys.exit(1)

    users = {}
    all_users = c.get("/users", headers=auth).json()["items"]
    by_email = {u["email"]: u["id"] for u in all_users}
    for email, roles, name in USERS:
        resp = c.post(
            "/users",
            json={"email": email, "password": "demo-password-1",
                  "display_name": name, "role_codes": roles},
            headers=INTERNAL,
        )
        created = ok(resp, "user " + email)
        if created is not None:
            users[email] = created["id"]
        else:
            users[email] = by_email[email]

    for email, name, cc, roles in GEO_USERS:
        resp = c.post(
            "/users",
            json={"email": email, "password": "demo-password-1",
                  "display_name": name, "country_code": cc,
                  "role_codes": roles},
            headers=INTERNAL,
        )
        ok(resp, "geo user " + email)

    teams = c.get("/teams", headers=auth).json()
    team = next((t for t in teams if t["name"] == TEAM_NAME), None)
    if team is None:
        team = ok(c.post("/teams", json={"name": TEAM_NAME}, headers=auth), "team")
    else:
        print("skip  team (already exists)")
    ok(
        c.post(
            "/teams/" + str(team["id"]) + "/members",
            json={"user_id": users["partner@example.com"], "team_role": "partner"},
            headers=auth,
        ),
        "team member partner",
    )

    channels = c.get("/content/channels", headers=auth).json()
    channel = next((ch for ch in channels if ch["code"] == CHANNEL_CODE), None)
    if channel is None:
        channel = ok(
            c.post(
                "/content/channels",
                json={"code": CHANNEL_CODE, "kind": "telegram",
                      "chat_id": "@wti_demo_channel", "language": "ru"},
                headers=auth,
            ),
            "channel",
        )
    else:
        print("skip  channel (already exists)")

    existing_items = c.get("/content/items", headers=auth).json()["items"]
    items = []
    for title, body in ITEMS:
        found = next((i for i in existing_items if i["title"] == title), None)
        if found is not None:
            items.append(found)
            print("skip  item «" + title + "»")
            continue
        items.append(ok(
            c.post(
                "/content/items",
                json={"title": title, "body_text": body, "language": "ru"},
                headers=auth,
            ),
            "item «" + title + "»",
        ))

    assets = c.get("/media/assets", headers=auth).json()
    if not any(a["content_item_id"] == items[0]["id"] for a in assets):
        ok(
            c.post(
                "/content/items/" + str(items[0]["id"]) + "/media/upload",
                files={"file": ("demo-photo.jpg", JPEG, "image/jpeg")},
                headers=auth,
            ),
            "photo for item 1",
        )
    else:
        print("skip  photo (already uploaded)")

    pubs = c.get("/content/publications", headers=auth).json()["items"]
    if not any(
        p["content_item_id"] == items[0]["id"] and p["channel_id"] == channel["id"]
        for p in pubs
    ):
        ok(
            c.post(
                "/content/publications",
                json={"content_item_id": items[0]["id"],
                      "channel_id": channel["id"], "mode": "manual_review"},
                headers=auth,
            ),
            "publication (manual review, pending)",
        )
    else:
        print("skip  publication (already exists)")

    print("")
    print("Demo data ready:")
    print("  team id=" + str(team["id"]) + ", channel id=" + str(channel["id"]) + ", "
          + "items: " + str([i["id"] for i in items]) + " (photo on " + str(items[0]["id"]) + ")")
    return 0


if __name__ == "__main__":
    sys.exit(main())
