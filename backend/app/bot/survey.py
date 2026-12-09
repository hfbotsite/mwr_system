"""D-066 (owner, 08.12.2026): the bot survey that replaced the main menu.

The definition is pure data and pure functions (no Telegram, no database):
the handlers in ``survey_handlers.py`` render it, ``survey_service.py``
stores the answers. Every option carries a stable ``code`` (what is stored)
and its RU / EN label (what is shown).

Flow (owner's script):
  value → (1 or 4) continent → city → companions → budget → result
        → (2 or 3) income_level → investment → training_form →
          sales_attitude → payout_frequency → career_view →
          travel_interests → result
Continents without package tours yet are stubs: the bot says the tours are
coming soon and returns to the continent choice.

Compliance (AGENTS.md invariants 4 and 7): the income questions ask the
person about THEIR wishes; the bot itself names no income figures and
promises nothing.
"""

from dataclasses import dataclass
from typing import Optional

RESULT = "result"
FIRST = "value"
TRAVEL_VALUES = ("v1", "v4")  # 1 and 4 → the travel branch

TRAVEL_CHAIN = ("continent", "city", "companions", "budget")
INCOME_CHAIN = (
    "income_level",
    "investment",
    "training_form",
    "sales_attitude",
    "payout_frequency",
    "career_view",
    "travel_interests",
)

MAX_CITIES = 2
CONSULTATION_DAYS = 14  # days offered for a Zoom consultation
CONSULTATION_HOURS = tuple(range(9, 21))  # 09:00 … 20:00, client's local time
# The time zones offered for a consultation, in the Windows® style the
# owner asked for (09.12.2026): the offset and the cities, not a bare
# "UTC+3". One zone per whole-hour offset from UTC−8 to UTC+12.
ZONES: tuple[tuple[int, str, str], ...] = (
    (-8, "Тихоокеанское время (США и Канада)", "Pacific Time (US & Canada)"),
    (-7, "Горное время (США и Канада)", "Mountain Time (US & Canada)"),
    (-6, "Центральное время (США и Канада)", "Central Time (US & Canada)"),
    (-5, "Восточное время (США и Канада)", "Eastern Time (US & Canada)"),
    (-4, "Галифакс, Сантьяго", "Halifax, Santiago"),
    (-3, "Бразилиа, Буэнос-Айрес", "Brasilia, Buenos Aires"),
    (-2, "Средняя Атлантика", "Mid-Atlantic"),
    (-1, "Азорские острова, Кабо-Верде", "Azores, Cape Verde"),
    (0, "Дублин, Лиссабон, Лондон", "Dublin, Lisbon, London"),
    (1, "Берлин, Рим, Париж, Стокгольм", "Berlin, Rome, Paris, Stockholm"),
    (2, "Афины, Киев, Каир", "Athens, Kyiv, Cairo"),
    (3, "Москва, Санкт-Петербург, Стамбул", "Moscow, St. Petersburg, Istanbul"),
    (4, "Баку, Дубай, Тбилиси, Ереван", "Baku, Dubai, Tbilisi, Yerevan"),
    (5, "Екатеринбург, Ташкент", "Yekaterinburg, Tashkent"),
    (6, "Астана, Алматы, Дакка", "Astana, Almaty, Dhaka"),
    (7, "Бангкок, Джакарта, Ханой", "Bangkok, Jakarta, Hanoi"),
    (8, "Пекин, Сингапур, Улан-Батор", "Beijing, Singapore, Ulaanbaatar"),
    (9, "Токио, Сеул", "Tokyo, Seoul"),
    (10, "Владивосток, Сидней", "Vladivostok, Sydney"),
    (11, "Магадан, Новая Каледония", "Magadan, New Caledonia"),
    (12, "Окленд, Веллингтон", "Auckland, Wellington"),
)
UTC_OFFSETS = tuple(zone[0] for zone in ZONES)


@dataclass(frozen=True)
class Option:
    code: str
    ru: str
    en: str

    def label(self, locale: str) -> str:
        return self.en if locale == "en" else self.ru


@dataclass(frozen=True)
class Step:
    """One question. ``multi`` steps take ``minimum`` … ``maximum`` picks
    (``maximum=None`` — no upper limit) and are confirmed with «Далее»."""

    code: str
    options: tuple[Option, ...]
    multi: bool = False
    minimum: int = 1
    maximum: Optional[int] = 1


# Continents in the owner's order; ``ready`` = package tours are listed.
CONTINENTS: tuple[tuple[Option, bool], ...] = (
    (Option("africa", "Африка", "Africa"), True),
    (Option("asia", "Азия", "Asia"), True),
    (Option("australia", "Австралия и Океания", "Australia & Oceania"), False),
    (Option("caribbean", "Карибы", "The Caribbean"), False),
    (Option("central_america", "Центральная Америка", "Central America"), False),
    (Option("europe", "Европа", "Europe"), False),
    (Option("north_america", "Северная Америка", "North America"), False),
    (Option("south_america", "Южная Америка", "South America"), False),
)
READY_CONTINENTS = frozenset(o.code for o, ready in CONTINENTS if ready)

# Cities with a package tour (owner's lists of 08.12.2026; the other
# continents will be added later).
CITIES: dict[str, tuple[Option, ...]] = {
    "africa": (
        Option("hurghada", "Хургада", "Hurghada"),
        Option("cairo", "Каир", "Cairo"),
        Option("zanzibar", "Занзибар", "Zanzibar"),
        Option("tunis", "Тунис", "Tunis"),
        Option("sharm_el_sheikh", "Шарм-эль-Шейх", "Sharm El Sheikh"),
    ),
    "asia": (
        Option("beijing", "Пекин, Китай", "Beijing, China"),
        Option("ulaanbaatar", "Улан-Батор, Монголия", "Ulaanbaatar, Mongolia"),
        Option("phu_quoc", "Фукуок, Вьетнам", "Phu Quoc, Vietnam"),
        Option("beppu", "Беппу, Япония", "Beppu, Japan"),
        Option("singapore", "Сингапур", "Singapore"),
        Option(
            "summit_cruise",
            "Круиз The Summit: Сингапур — Пенанг (Малайзия) — Пхукет (Таиланд)",
            "The Summit Cruise: Singapore — Penang (Malaysia) — Phuket (Thailand)",
        ),
        Option("tibet", "Тибет, Китай", "Tibet, China"),
        Option("bodrum", "Бодрум, Турция", "Bodrum, Turkey"),
        Option("fuji", "Район горы Фудзи, Япония", "Mount Fuji area, Japan"),
    ),
}

STEPS: dict[str, Step] = {
    FIRST: Step(
        FIRST,
        (
            Option("v1", "Любовь / семья / отношения", "Love / family / relationships"),
            Option("v2", "Финансовое состояние / карьера", "Finances / career"),
            Option(
                "v3",
                "Окружение / общение / саморазвитие",
                "Community / communication / personal growth",
            ),
            Option(
                "v4",
                "Путешествия / развлечения / здоровье / комфорт",
                "Travel / entertainment / health / comfort",
            ),
        ),
    ),
    "continent": Step("continent", tuple(o for o, _ in CONTINENTS)),
    "city": Step(
        "city", (), multi=True, minimum=1, maximum=MAX_CITIES
    ),  # options depend on the continent
    "companions": Step(
        "companions",
        (
            Option("alone", "Только я", "Just me"),
            Option("couple", "Я с партнёром (2 взрослых)", "With a partner (2 adults)"),
            Option("friends", "С друзьями (3 взрослых)", "With friends (3 adults)"),
            Option("family", "Семья (2 взрослых и 2 ребёнка)", "Family (2 adults and 2 children)"),
        ),
    ),
    "budget": Step(
        "budget",
        (
            Option("b1", "До 1500$", "Up to $1,500"),
            Option("b2", "От 1500$ до 3000$", "$1,500 to $3,000"),
            Option("b3", "3000$ и более", "$3,000 and more"),
        ),
    ),
    "income_level": Step(
        "income_level",
        (
            Option("i1", "До 1200$", "Up to $1,200"),
            Option("i2", "До 4500$", "Up to $4,500"),
            Option("i3", "До 10000$", "Up to $10,000"),
            Option("i4", "Более 10000$", "More than $10,000"),
        ),
    ),
    "investment": Step(
        "investment",
        (
            Option("n1", "До 100$", "Up to $100"),
            Option("n2", "До 600$", "Up to $600"),
            Option("n3", "До 1000$", "Up to $1,000"),
            Option("n4", "Более 1000$", "More than $1,000"),
        ),
    ),
    "training_form": Step(
        "training_form",
        (
            Option("video_audio", "Видео / аудио", "Video / audio"),
            Option("zoom", "Zoom", "Zoom"),
            Option("in_person", "Личная встреча", "In-person meeting"),
        ),
    ),
    "sales_attitude": Step(
        "sales_attitude",
        (
            Option("s1", "Ничего об этом не знаю", "I know nothing about it"),
            Option(
                "s2",
                "Владею темой, но не имею опыта продаж",
                "I know the subject but have no sales experience",
            ),
            Option(
                "s3",
                "Имею опыт, чтобы понимать, как зарабатывать на продажах",
                "I have the experience to understand how to earn from sales",
            ),
        ),
    ),
    "payout_frequency": Step(
        "payout_frequency",
        (
            Option("p_month", "Раз в месяц", "Once a month"),
            Option("p_week", "Раз в неделю", "Once a week"),
            Option("p_day", "Раз в день", "Once a day"),
        ),
    ),
    "career_view": Step(
        "career_view",
        (
            Option("c1", "Один проект / одна выплата", "One project / one payment"),
            Option(
                "c2",
                "Игра вдолгую с возможностью расти / постоянные выплаты",
                "A long game with room to grow / regular payments",
            ),
            Option("c3", "Растущий доход", "Growing income"),
        ),
    ),
    "travel_interests": Step(
        "travel_interests",
        (
            Option("t_shows", "Шоу", "Shows"),
            Option("t_shore", "Береговые экскурсии", "Shore excursions"),
            Option("t_photo", "Фототуры", "Photo tours"),
            Option("t_private_sightseeing", "Частные обзорные туры", "Private sightseeing tours"),
            Option("t_public_transport", "Туры на общественном транспорте", "Public transport tours"),
            Option("t_extreme", "Экстремальные виды спорта", "Extreme sports"),
            Option("t_full_day", "Туры на целый день", "Full-day tours"),
            Option("t_half_day", "Туры на полдня", "Half-day tours"),
            Option("t_car", "Автомобильные туры", "Car tours"),
            Option("t_bus", "Автобусные туры", "Bus tours"),
            Option("t_theatre", "Театральные представления", "Theatre performances"),
            Option("t_luxury_cars", "Экскурсии на автомобилях класса люкс", "Luxury car tours"),
            Option("t_private_luxury", "Частные и роскошные виллы", "Private and luxurious villas"),
            Option("t_food", "Еда и напитки", "Food and drinks"),
            Option("t_small_groups", "Небольшие группы", "Small groups"),
            Option("t_railway", "Железнодорожные туры", "Railway tours"),
            Option("t_walking", "Пешеходные туры", "Walking tours"),
            Option("t_culture", "Культурные туры", "Cultural tours"),
            Option("t_city", "Городские туры", "City tours"),
            Option("t_carefree_shore", "Беззаботные береговые экскурсии", "Carefree shore excursions"),
            Option("t_day_trips", "Однодневные поездки", "Day trips"),
            Option("t_audio_guides", "Аудиогиды", "Audio guides"),
            Option("t_history", "Исторические туры", "Historical tours"),
            Option("t_ports", "Туры по портам захода", "Port-of-call tours"),
        ),
        multi=True,
        minimum=1,
        maximum=None,
    ),
}

# The bot's own words (RU / EN). The questions follow the owner's script.
TEXTS: dict[str, dict[str, str]] = {
    "q_value": {
        "ru": "Что представляет для вас наивысшую ценность? Выберите 1 пункт.",
        "en": "What matters most to you? Choose one option.",
    },
    "pick_one": {
        "ru": "Выберите вариант, нажав на кнопку.",
        "en": "Please choose an option by tapping a button.",
    },
    "pick_minimum": {
        "ru": "Выберите хотя бы один вариант.",
        "en": "Please choose at least one option.",
    },
    "q_continent": {"ru": "Куда вы мечтаете поехать?", "en": "Where do you dream of going?"},
    "continent_soon": {
        "ru": "Пакетные туры по этому направлению скоро появятся. Пока выберите другое направление.",
        "en": "Package tours for this destination are coming soon. For now, please choose another destination.",
    },
    "q_city": {"ru": "Выберите город — один или два.", "en": "Choose a city — one or two."},
    "city_too_many": {
        "ru": "Можно выбрать не больше двух городов.",
        "en": "You can choose up to two cities.",
    },
    "q_companions": {"ru": "Кто поедет с вами?", "en": "Who will be travelling with you?"},
    "q_budget": {"ru": "Какой у вас бюджет?", "en": "What is your budget?"},
    "q_income_level": {
        "ru": "Желаемый уровень дохода в месяц?",
        "en": "What monthly income would you like to reach?",
    },
    "q_investment": {
        "ru": "Сколько вы готовы вложить, чтобы достичь цели?",
        "en": "How much are you ready to invest to reach your goal?",
    },
    "q_training_form": {
        "ru": "Какая форма обучения вам подходит?",
        "en": "Which training format suits you?",
    },
    "q_sales_attitude": {
        "ru": "Как вы относитесь к прямым продажам?",
        "en": "How do you feel about direct sales?",
    },
    "q_payout_frequency": {
        "ru": "Какая регулярность выплат вам подходит?",
        "en": "How often would you like to be paid?",
    },
    "q_career_view": {
        "ru": "Как вы видите свой опыт и желание расти по карьерной лестнице?",
        "en": "How do you see your experience and your wish to grow up the career ladder?",
    },
    "q_travel_interests": {
        "ru": "Чем хотели бы заниматься в путешествиях? Выберите один или несколько вариантов.",
        "en": "What would you like to do while travelling? Choose one or more options.",
    },
    "next": {"ru": "Далее", "en": "Next"},
    "chosen": {"ru": "Выбрано:", "en": "Selected:"},
    "result": {
        "ru": "Спасибо! Ваши ответы сохранены.",
        "en": "Thank you! Your answers have been saved.",
    },
    "home_hint": {
        "ru": "Кнопка «На главную» возвращает к первому вопросу.",
        "en": "The “Home” button brings you back to the first question.",
    },
    "learn_more": {"ru": "Изучить подробности", "en": "Learn more"},
    "consult_ready": {
        "ru": "Нужна персональная консультация в Zoom",
        "en": "I need a personal Zoom consultation",
    },
    "q_day": {"ru": "На какой день записать консультацию?", "en": "Which day shall we book the consultation for?"},
    "q_clock": {"ru": "На какое время?", "en": "What time works for you?"},
    "q_zone": {"ru": "Выберите ваш часовой пояс.", "en": "Choose your time zone."},
    "booked": {
        "ru": "Заявка на консультацию принята: {day} в {clock} ({offset}). Сотрудник свяжется с вами.",
        "en": "Your consultation request is accepted: {day} at {clock} ({offset}). A team member will contact you.",
    },
}

# Names of the survey questions for the STAFF (the organizer task is
# written in Russian whatever language the client used; owner's request
# 09.12.2026). Keys are the step codes.
STEP_TITLES_RU: dict[str, str] = {
    "value": "Ценность",
    "continent": "Континент",
    "city": "Города",
    "companions": "Кто едет",
    "budget": "Бюджет",
    "income_level": "Желаемый доход в месяц",
    "investment": "Готовность вложить",
    "training_form": "Форма обучения",
    "sales_attitude": "Отношение к прямым продажам",
    "payout_frequency": "Регулярность выплат",
    "career_view": "Карьерные ожидания",
    "travel_interests": "Интересы в путешествиях",
}

WEEKDAYS = {
    "ru": ("пн", "вт", "ср", "чт", "пт", "сб", "вс"),
    "en": ("Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"),
}
MONTHS_EN = (
    "Jan", "Feb", "Mar", "Apr", "May", "Jun",
    "Jul", "Aug", "Sep", "Oct", "Nov", "Dec",
)


def zone_label(utc_offset: int, locale: str) -> str:
    """«(UTC+03:00) Москва, Санкт-Петербург, Стамбул» — the Windows® style."""
    cities = next(
        (z[2] if locale == "en" else z[1] for z in ZONES if z[0] == utc_offset), ""
    )
    if utc_offset == 0:
        return f"(UTC) {cities}"
    sign = "+" if utc_offset > 0 else "−"
    return f"(UTC{sign}{abs(utc_offset):02d}:00) {cities}"


def zone_by_label(label: str) -> Optional[int]:
    """The offset of a pressed zone button (either language), or None."""
    wanted = label.strip()
    for offset in UTC_OFFSETS:
        if wanted in (zone_label(offset, "ru"), zone_label(offset, "en")):
            return offset
    return None


def answers_ru(answers: dict) -> list[tuple[str, str]]:
    """The survey answers for the STAFF: (the Russian name of the question,
    the Russian names of the chosen options) — in the order the client met
    the questions, whatever language the client used."""
    result = []
    for code, codes in (answers or {}).items():
        step = STEPS.get(code)
        if step is None or not codes:
            continue
        names = [option.ru for option in step_options(step, answers) if option.code in codes]
        if names:
            result.append((STEP_TITLES_RU[code], ", ".join(names)))
    return result


def t(locale: str, key: str, **values: object) -> str:
    return TEXTS[key]["en" if locale == "en" else "ru"].format(**values)


def day_label(day, locale: str) -> str:
    """«пт 12.12» / «Fri 12 Dec» for a ``datetime.date``."""
    weekday = WEEKDAYS["en" if locale == "en" else "ru"][day.weekday()]
    if locale == "en":
        return f"{weekday} {day.day} {MONTHS_EN[day.month - 1]}"
    return f"{weekday} {day.day:02d}.{day.month:02d}"


def chain(value_code: object) -> tuple[str, ...]:
    """The questions that follow the first answer."""
    return TRAVEL_CHAIN if value_code in TRAVEL_VALUES else INCOME_CHAIN


def next_step(answers: dict) -> str:
    """The first unanswered question after the stored ``answers``
    (``{step: [codes]}``), or ``RESULT`` when the branch is complete.
    The stored answers decide — not the dialog memory: a restart or a
    language switch resumes at the same question (AGENTS.md: a returning
    user is never qualified from scratch)."""
    value = answers.get(FIRST)
    if not value:
        return FIRST
    for code in chain(value[0]):
        if not answers.get(code):
            return code
    return RESULT


def step_options(step: Step, answers: dict) -> tuple[Option, ...]:
    """Options of a step; the cities follow the chosen continent."""
    if step.code == "city":
        return CITIES.get((answers.get("continent") or [""])[0], ())
    return step.options


def option_by_label(options: tuple[Option, ...], label: str) -> Optional[Option]:
    """An option by its label in either language (mixed-language input)."""
    wanted = label.strip()
    for option in options:
        if wanted in (option.ru, option.en):
            return option
    return None


def pick_error(step: Step, picks: list[str]) -> Optional[str]:
    """``pick_minimum`` / ``city_too_many`` / None for a valid selection."""
    if step.multi and len(picks) < step.minimum:
        return "pick_minimum"
    if step.multi and step.maximum is not None and len(picks) > step.maximum:
        return "city_too_many"
    return None


def branch_intent(value_code: str) -> str:
    """The self-declared intent (CRM reference code) of the first answer:
    the travel values — «путешествия», the others — «дополнительный доход»
    (the owner's script sends 2 and 3 down the income branch)."""
    return "travel_user" if value_code in TRAVEL_VALUES else "passive_income"


def city_names(codes: list[str], locale: str) -> str:
    """Human-readable names of stored city codes (any continent)."""
    every = {o.code: o for cities in CITIES.values() for o in cities}
    return ", ".join(
        every[code].label(locale) for code in codes if code in every
    ) or "—"


def consultation_title(locale: str, username: str | None, user_id: int) -> str:
    """Organizer task title (owner's wording): «Консультация для
    пользователя @nickname»; a person without a Telegram username is
    named by the internal number so the employee can still find them."""
    who = f"@{username}" if username else f"#{user_id}"
    if locale == "en":
        return f"Consultation for user {who}"
    return f"Консультация для пользователя {who}"
