"""RU/EN user-facing texts and menu labels for the router bot (MVP-004/005).

Neutral scenario stubs only: the menu buttons answer with informational
placeholders — NO business promises (AGENTS.md invariant 4). MVP-005 adds
the intent flow: an intent proposal is a QUESTION to the user ("Is that
right?") — the engine only proposes, the user decides; intent names shown
to the user come from the intents reference (localized there).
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
    "language": {"ru": "RU / EN", "en": "RU / EN"},
    "country": {"ru": "Сменить страну", "en": "Country"},
}

MINI_APP_LABEL: Final[dict[str, str]] = {
    "ru": "Открыть приложение",
    "en": "Open Mini App",
}

# First-touch scenario (D-035 Этапы 1–3, owner's script): five interest
# buttons on the very first /start, verbatim from the owner's model.
FIRST_TOUCH_BUTTONS: Final[dict[str, dict[str, str]]] = {
    "travel": {
        "ru": "Хочу больше путешествовать",
        "en": "I want to travel more",
    },
    "membership": {
        "ru": "Хочу узнать о MWR Life и Travel Advantage",
        "en": "I want to learn about MWR Life and Travel Advantage",
    },
    "income": {
        "ru": "Интересует дополнительный доход",
        "en": "I'm interested in additional income",
    },
    "business": {
        "ru": "Интересует партнёрский бизнес",
        "en": "I'm interested in the partner business",
    },
    "consultation": {
        "ru": "Хочу пообщаться лично",
        "en": "I want to talk in person",
    },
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
        "intent_proposal": "Похоже, вас интересует «{intent}». Верно?",
        "intent_proposal_yes": "Да",
        "intent_proposal_manual": "Выбрать самому",
        "intent_pick_prompt": "Выберите, что вам интересно:",
        "intent_saved": "Сохранено: {intent}.",
        "free_text_hint": (
            "Я пока понимаю только кнопки меню — выберите раздел ниже."
        ),
        "first_touch_greeting": "Привет! 👋\n\nДобро пожаловать!\nЗдесь мы собираем интересные направления для путешествий, рассказываем о возможностях туристического клуба MWR Life и программы лояльности Travel Advantage, делимся полезными материалами, рассказываем о специальных ценах и предложениях на отели, авиабилеты, круизы, аренду авто и другие туристические услуги.\nЧтобы показывать тебе действительно интересную информацию, давай немного познакомимся.\n\nЧто тебе сейчас интереснее всего?",
        "channel_rec_travel": (
            "У нас есть канал с подборками направлений, туристическими "
            "новостями, интересными местами и материалами о возможностях "
            "путешествий. Можешь подписаться и следить за обновлениями."
        ),
        "channel_rec_business": (
            "Мы также публикуем материалы о партнёрской модели, развитии "
            "команды и возможностях работы в туристическом направлении. "
            "Здесь можно познакомиться с информацией без обязательств."
        ),
        "channel_subscribe": "Подписаться на канал",
        "menu_after_rec": (
            "Спасибо! Теперь выберите раздел меню ниже — я буду держать вас "
            "в курсе."
        ),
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
        "intent_proposal": "Looks like you are interested in {intent}. Is that right?",
        "intent_proposal_yes": "Yes",
        "intent_proposal_manual": "Choose myself",
        "intent_pick_prompt": "Please pick what interests you:",
        "intent_saved": "Saved: {intent}.",
        "free_text_hint": (
            "For now I only understand the menu buttons — please pick a section below."
        ),
        "first_touch_greeting": "Hi! 👋\n\nWelcome!\nHere we collect interesting travel destinations, tell you about the opportunities of the MWR Life travel club and the Travel Advantage loyalty program, share useful materials, and cover special prices and offers on hotels, flights, cruises, car rentals and other travel services.\nTo show you information that really interests you, let's get to know each other a little.\n\nWhat interests you most right now?",
        "channel_rec_travel": (
            "We have a channel with destination picks, travel news, "
            "interesting places and materials about travel opportunities. "
            "Feel free to subscribe and follow the updates."
        ),
        "channel_rec_business": (
            "We also publish materials about the partner model, team "
            "development and opportunities in the travel direction. Here you "
            "can get acquainted with the information without any obligations."
        ),
        "channel_subscribe": "Subscribe to the channel",
        "menu_after_rec": (
            "Thank you! Now pick a section from the menu below — I will keep "
            "you posted."
        ),
        "error": "Something went wrong. Please try again later.",
    },
}


def text(locale: str, key: str, **kwargs: object) -> str:
    """Localized text with graceful fallback to English, then the key."""
    template = TEXTS.get(locale, TEXTS["en"]).get(key)
    if template is None:
        template = TEXTS["en"].get(key, key)
    return template.format(**kwargs) if kwargs else template
