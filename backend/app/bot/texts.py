"""RU/EN user-facing texts and menu labels for the router bot (MVP-004/005).

D-058 (owner, 08.12.2026): the Travel / Special rates / Income buttons answer
with the owner-approved texts (RU and EN). They name no income figures
and promise no income: the Income text only says the income depends on the
person's own effort (AGENTS.md invariant 4). MVP-005 adds
the intent flow: an intent proposal is a QUESTION to the user ("Is that
right?") — the engine only proposes, the user decides; intent names shown
to the user come from the intents reference (localized there).
"""

from typing import Final

LOCALES: Final[tuple[str, ...]] = ("ru", "en")

# Bottom buttons of the reply keyboards (D-066, owner; corrected
# 09.12.2026): «RU / EN» and the country stand on the FIRST survey step
# only; every later screen carries one button, «На главную». Handlers match
# either language. The main menu (sections, «Консультация», «Мой профиль»)
# was removed by the owner's decision — the survey in bot/survey.py
# replaced it.
MENU_LABELS: Final[dict[str, dict[str, str]]] = {
    # Telegram gives bot buttons no colours: the buttons are told apart by
    # an emoji accent in front of the name (owner, 09.12.2026).
    "language": {"ru": "🌐 RU / EN", "en": "🌐 RU / EN"},
    "country": {"ru": "🌍 Сменить страну", "en": "🌍 Country"},
    "home": {"ru": "🏠 На главную", "en": "🏠 Home"},
    # «Назад» stands under «На главную» on every screen after the first
    # question and returns to the previous question (owner, 09.12.2026).
    "back": {"ru": "⬅️ Назад", "en": "⬅️ Back"},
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
        "travel": "🌍 Мир ближе, чем кажется!\n✈️ Новые направления, идеи и вдохновение для следующих поездок — коротко и по делу.\n🏖 Отель, перелёт, круиз или аренда авто — соберите путешествие под себя.\nПодпишитесь на наш канал: там подборки направлений и свежие предложения.",
        "membership": "🤝 Программа лояльности Travel Advantage\n🏨 Специальные цены на отели, перелёты, круизы, аренду авто и экскурсии.\n🎁 Life Experiences — впечатления, которые остаются с вами.\nХотите понять, подходит ли вам? Нажмите «Консультация».",
        "income": "✨ Членство в MWR Life — клуб для тех, кто любит путешествовать.\n🌍 Возможность строить своё дело в туризме — в своём темпе и из любой точки мира.\n🎓 Обучение, инструменты и поддержка партнёрского сообщества.\n📈 Доход зависит от ваших усилий и результатов.\nХотите узнать подробнее? Нажмите «Консультация» — расскажем без навязывания.",
        "consultation_requested": (
            "Ваш запрос на консультацию принят. Ответственный сотрудник "
            "свяжется с вами."
        ),
        "consultation_already_open": (
            "Ваш запрос на консультацию уже принят. Ответственный "
            "сотрудник свяжется с вами — новой заявки не требуется."
        ),
        "language_changed": "Язык изменён на русский.",
        "country_select": "Выберите вашу страну:",
        "country_changed": "Страна сохранена: {country}.",
        "country_unavailable": "Эта страна сейчас недоступна для выбора.",
        "country_not_found": (
            "Страна не распознана. Выберите страну из списка ниже."
        ),
        "my_status_header": "Ваш статус:",
        "profile_title": "Ваш профиль",
        "profile_name": "Имя: {name}",
        "profile_telegram": "Telegram: @{username}",
        "profile_language": "Язык: русский",
        "profile_interests": "Интересы: {interests}",
        "profile_interests_empty": "Интересы: пока не выбраны",
        "profile_membership": "Членство: {status}",
        "membership_not_started": "вы ещё не регистрировались",
        "membership_link_sent": "ссылка для регистрации отправлена",
        "membership_awaiting_confirmation": "регистрация на проверке",
        "membership_registration_confirmed": "вы зарегистрированы",
        "membership_active_membership_confirmed": "вы активный член",
        "membership_rejected": "регистрация не подтверждена",
        "membership_needs_review": "регистрация на проверке",
        "membership_unknown": "уточняется",
        "profile_consultation_open": "Консультация: заявка принята, с вами свяжутся",
        "profile_partner_header": "Для партнёра",
        "profile_partner_link": "Ссылка для приглашений: {url}",
        "profile_partner_no_link": "Ссылка для приглашений: ещё не создана",
        "profile_partner_ref": "Ссылка MWR Life: {url}",
        "profile_partner_ref_unset": "Ссылка MWR Life: не задана",
        "profile_partner_stats": "Переходов по ссылке: {touches}, оставили контакт: {contacts}",
        "profile_partner_teams": "Команда: {teams}",
        "profile_hint_wait": "С вами свяжется ответственный сотрудник.",
        "profile_hint_register": "Чтобы узнать о специальных ценах, нажмите «Специальные цены».",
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
        "home": "Главное меню — выберите раздел ниже.",
        "home": "Main menu — choose a section below.",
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
        "travel": "🌍 The world is closer than you think!\n✈️ New destinations, ideas and inspiration for your next trip — short and to the point.\n🏖 A hotel, a flight, a cruise or a car — build the journey that fits you.\nFollow our channel for destination picks and fresh offers.",
        "membership": "🤝 The Travel Advantage loyalty programme\n🏨 Special rates on hotels, flights, cruises, car rentals and excursions.\n🎁 Life Experiences — moments that stay with you.\nCurious whether it fits you? Tap “Consultation”.",
        "income": "✨ MWR Life membership — a club for people who love to travel.\n🌍 A way to build your own business in travel — at your pace, from anywhere.\n🎛 Training, tools and a community of partners.\n📈 Income depends on your own effort and results.\nWant to learn more? Tap “Consultation” — no pressure, just the facts.",
        "consultation_requested": (
            "Your consultation request has been received. "
            "A responsible team member will contact you."
        ),
        "consultation_already_open": (
            "Your consultation request is already in. A responsible "
            "employee will contact you — no new request is needed."
        ),
        "language_changed": "Language switched to English.",
        "country_select": "Select your country:",
        "country_changed": "Country saved: {country}.",
        "country_unavailable": "This country is currently unavailable for selection.",
        "country_not_found": "Country not recognized. Please pick a country from the list below.",
        "my_status_header": "Your status:",
        "profile_title": "Your profile",
        "profile_name": "Name: {name}",
        "profile_telegram": "Telegram: @{username}",
        "profile_language": "Language: English",
        "profile_interests": "Interests: {interests}",
        "profile_interests_empty": "Interests: not chosen yet",
        "profile_membership": "Membership: {status}",
        "membership_not_started": "you have not registered yet",
        "membership_link_sent": "registration link sent",
        "membership_awaiting_confirmation": "registration is being verified",
        "membership_registration_confirmed": "you are registered",
        "membership_active_membership_confirmed": "you are an active member",
        "membership_rejected": "registration was not confirmed",
        "membership_needs_review": "registration is being verified",
        "membership_unknown": "to be confirmed",
        "profile_consultation_open": "Consultation: request accepted, you will be contacted",
        "profile_partner_header": "For partners",
        "profile_partner_link": "Invitation link: {url}",
        "profile_partner_no_link": "Invitation link: not created yet",
        "profile_partner_ref": "MWR Life link: {url}",
        "profile_partner_ref_unset": "MWR Life link: not set",
        "profile_partner_stats": "Link visits: {touches}, left contact: {contacts}",
        "profile_partner_teams": "Team: {teams}",
        "profile_hint_wait": "A responsible employee will contact you.",
        "profile_hint_register": "To learn about special rates, tap “Special rates”.",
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
