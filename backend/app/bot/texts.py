"""RU/EN user-facing texts and menu labels for the router bot (MVP-004).

Neutral scenario stubs only: the menu buttons answer with informational
placeholders — NO business promises (AGENTS.md invariant 4). Scenario
logic (Intent Engine) arrives with MVP-005; these texts are deliberate
placeholders for that task.
"""

from typing import Final

LOCALES: Final[tuple[str, ...]] = ("ru", "en")

# Main menu labels (ReplyKeyboard); handlers match either language so a
# user can switch locale and keep pressing the visible buttons.
MENU_LABELS: Final[dict[str, dict[str, str]]] = {
    "travel": {"ru": "Путешествия", "en": "Travel"},
    "membership": {"ru": "Членство", "en": "Membership"},
    "income": {"ru": "Доход", "en": "Income"},
    "consultation": {"ru": "Консультация", "en": "Consultation"},
    "my_status": {"ru": "Мой статус", "en": "My status"},
    "language": {"ru": "Сменить язык", "en": "Language"},
    "country": {"ru": "Сменить страну", "en": "Country"},
}

MINI_APP_LABEL: Final[dict[str, str]] = {
    "ru": "Открыть приложение",
    "en": "Open Mini App",
}

TEXTS: Final[dict[str, dict[str, str]]] = {
    "ru": {
        "start_new": (
            "Добро пожаловать! Это платформа World Travel Insider. "
            "Выберите вашу страну, чтобы мы могли показывать "
            "актуальную информацию."
        ),
        "start_back": "С возвращением! Ваш контекст восстановлен.",
        "travel": (
            "Раздел «Путешествия»: информационные материалы о "
            "путешествиях появятся здесь позже."
        ),
        "membership": (
            "Раздел «Членство»: информационные материалы появятся здесь позже."
        ),
        "income": (
            "Раздел «Доход»: информационные материалы появятся здесь позже."
        ),
        "consultation_requested": (
            "Ваш запрос на консультацию принят. Ответственный сотрудник "
            "свяжется с вами."
        ),
        "language_changed": "Язык изменён на русский.",
        "country_select": "Выберите вашу страну:",
        "country_changed": "Страна сохранена: {country}.",
        "country_unavailable": "Эта страна сейчас недоступна для выбора.",
        "country_not_found": (
            "Страна не распознана. Выберите страну из списка ниже."
        ),
        "my_status_header": "Ваш статус:",
        "my_status_country": "Страна: {country}",
        "my_status_country_unset": "Страна: не выбрана",
        "my_status_registration": "Регистрация: {status}",
        "error": "Произошла ошибка. Попробуйте позже.",
    },
    "en": {
        "start_new": (
            "Welcome! This is the World Travel Insider platform. "
            "Please select your country so we can show you "
            "relevant information."
        ),
        "start_back": "Welcome back! Your context has been restored.",
        "travel": (
            "Travel section: informational travel materials will appear "
            "here later."
        ),
        "membership": (
            "Membership section: informational materials will appear here later."
        ),
        "income": (
            "Income section: informational materials will appear here later."
        ),
        "consultation_requested": (
            "Your consultation request has been received. "
            "A responsible team member will contact you."
        ),
        "language_changed": "Language switched to English.",
        "country_select": "Select your country:",
        "country_changed": "Country saved: {country}.",
        "country_unavailable": "This country is currently unavailable for selection.",
        "country_not_found": "Country not recognized. Please pick a country from the list below.",
        "my_status_header": "Your status:",
        "my_status_country": "Country: {country}",
        "my_status_country_unset": "Country: not set",
        "my_status_registration": "Registration: {status}",
        "error": "Something went wrong. Please try again later.",
    },
}


def text(locale: str, key: str, **kwargs: object) -> str:
    """Localized text with graceful fallback to English, then the key."""
    template = TEXTS.get(locale, TEXTS["en"]).get(key)
    if template is None:
        template = TEXTS["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template
