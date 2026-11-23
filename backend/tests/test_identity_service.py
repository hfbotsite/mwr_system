"""Owner bootstrap service, CLI arg parsing, schema normalization tests."""

import pytest
from pydantic import ValidationError
from sqlalchemy import select

from app.cli import build_parser
from app.models.identity import Role, User
from app.schemas.identity import LoginIn, TelegramAccountOut, UserCreate
from app.services.identity import create_owner


async def test_create_owner_creates_user_role_and_password(session) -> None:
    user = await create_owner(session, "Boss@Example.COM", "strong-password-1")

    assert user.email == "boss@example.com"  # normalized
    assert user.status == "active"
    assert user.password_hash.startswith("pbkdf2_sha256$600000$")
    assert "strong-password-1" not in user.password_hash

    fetched = (
        (await session.execute(select(User).where(User.id == user.id)))
        .scalars()
        .one()
    )
    assert [role.code for role in fetched.roles] == ["owner"]
    assert fetched.password_hash is not None


async def test_create_owner_duplicate_email_raises_value_error(session) -> None:
    await create_owner(session, "dup-owner@example.com", "strong-password-1")
    with pytest.raises(ValueError, match="already exists"):
        await create_owner(session, "dup-owner@example.com", "another-password-1")


def test_cli_parser_accepts_create_owner_args() -> None:
    args = build_parser().parse_args(
        ["create-owner", "--email", "a@example.com", "--password", "secret-123"]
    )
    assert args.command == "create-owner"
    assert args.email == "a@example.com"
    assert args.password == "secret-123"


def test_cli_parser_requires_arguments() -> None:
    with pytest.raises(SystemExit):
        build_parser().parse_args(["create-owner", "--email", "a@example.com"])
    with pytest.raises(SystemExit):
        build_parser().parse_args([])


def test_user_create_email_normalized_to_lowercase() -> None:
    payload = UserCreate(email="User@X.COM", password="password-123")
    assert str(payload.email) == "user@x.com"
    assert UserCreate(email="  spaced@example.com ").email == "spaced@example.com"


def test_user_create_password_min_length_8() -> None:
    with pytest.raises(ValidationError):
        UserCreate(email="a@example.com", password="short7")
    # Exactly 8 is accepted.
    assert UserCreate(email="a@example.com", password="12345678").password == "12345678"


def test_login_in_email_normalized() -> None:
    payload = LoginIn(email="Someone@Example.COM", password="x")
    assert payload.email == "someone@example.com"


def test_telegram_account_out_schema_fields() -> None:
    account = TelegramAccountOut(
        telegram_user_id=777_001,
        username="happy",
        first_name="Happy",
        last_name=None,
        language_code="ru",
        is_primary=True,
        authenticated_at=None,
    )
    assert account.model_dump() == {
        "telegram_user_id": 777_001,
        "username": "happy",
        "first_name": "Happy",
        "last_name": None,
        "language_code": "ru",
        "is_primary": True,
        "authenticated_at": None,
    }
