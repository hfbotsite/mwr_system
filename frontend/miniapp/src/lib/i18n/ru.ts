// RU strings (flat keys; EN mirrors the same keys — see ./en.ts).
// Compliance: neutral texts only — no company mentions, no income promises.
const ru = {
  brand: "World Travel Insider",
  tagline: "Платформа о путешествиях и возможностях",

  nav_home: "Главная",
  nav_travel: "Путешествия",
  nav_interests: "Интересы",
  nav_faq: "Вопросы",
  nav_settings: "Настройки",

  common_loading: "Загрузка…",
  common_error: "Что-то пошло не так. Попробуйте ещё раз.",
  common_retry: "Повторить",
  common_back: "Назад",
  common_save: "Сохранить",
  common_close: "Закрыть",

  telegram_required_title: "Откройте через Telegram",
  telegram_required_body:
    "Этот раздел доступен внутри Telegram. Откройте приложение через меню бота.",

  home_greeting: "Привет, {name}!",
  home_greeting_generic: "Добро пожаловать!",
  home_intents_title: "Ваши текущие интересы",
  home_intents_empty: "Интересы пока не выбраны.",
  home_intents_hint: "Выбрать интересы",
  home_status_title: "Статус регистрации",
  home_sections_title: "Все разделы",

  section_materials_pending: "Материалы готовятся",
  section_pending_body:
    "Мы готовим материалы этого раздела. Загляните позже или задайте вопрос через личную консультацию.",
  section_consult_cta: "Задать вопрос",

  travel_title: "Путешествия",
  travel_body:
    "Здесь появятся материалы о планировании путешествий: направления, идеи для поездок и практические заметки.",

  travel_advantage_title: "Travel Advantage",
  membership_title: "Членство",
  income_title: "Возможности дохода",
  business_title: "Бизнес",

  faq_title: "Частые вопросы",
  faq_q1: "Что такое World Travel Insider?",
  faq_a1:
    "Это платформа о путешествиях и возможностях: материалы, подборки и личные консультации.",
  faq_q2: "Как сменить язык интерфейса?",
  faq_a2:
    "Откройте «Настройки» и выберите язык — русский или английский. Выбор сохраняется в профиле.",
  faq_q3: "Как указать страну?",
  faq_a3:
    "В «Настройках» выберите страну из списка доступных. Список зависит от географии работы платформы.",
  faq_q4: "Что такое интересы?",
  faq_a4:
    "Интересы — это то, что вам сейчас актуально: путешествия, членство, доход, бизнес или консультация. Их можно менять в любой момент.",
  faq_q5: "Как запросить консультацию?",
  faq_a5:
    "Откройте раздел «Консультация», опишите вопрос — запрос будет передан команде, и с вами свяжутся.",
  faq_q6: "Кто выдаёт ссылку на регистрацию?",
  faq_a6:
    "Персональная ссылка выдаётся ботом в рамках сценария регистрации. Подтверждение регистрации выполняется вручную командой платформы.",
  faq_q7: "Как управлять согласиями?",
  faq_a7:
    "В «Настройках» есть блок «Приватность»: согласия можно отозвать в любой момент.",

  consultation_title: "Запрос консультации",
  consultation_description:
    "Опишите ваш вопрос — команда платформы свяжется с вами.",
  consultation_summary_label: "Ваш вопрос",
  consultation_summary_placeholder: "Например: интересуют направления для отпуска осенью",
  consultation_submit: "Отправить запрос",
  consultation_success:
    "Запрос принят. Мы свяжемся с вами — уведомление придёт в бот.",
  consultation_empty_error: "Опишите ваш вопрос перед отправкой.",

  interests_title: "Мои интересы",
  interests_description:
    "Отметьте, что вам сейчас актуально. Выбор можно изменить в любой момент.",
  interests_selected_badge: "Выбрано",
  interests_mark: "Выбрать",
  interests_unmark: "Убрать",

  settings_title: "Язык и страна",
  settings_language_label: "Язык интерфейса",
  settings_country_label: "Страна",
  settings_country_placeholder: "Выберите страну",
  settings_country_saved: "Страна обновлена",
  settings_privacy_title: "Приватность",
  settings_privacy_hint:
    "Согласия можно отозвать в любой момент; история изменений сохраняется.",
  consent_marketing_messages: "Маркетинговые сообщения",
  consent_data_processing: "Обработка персональных данных",
  consent_changed_at: "Изменено: {time}",
  consent_not_set: "Не выбрано",
  settings_locale_saved: "Язык обновлён",

  consent_dialog_title: "Согласия",
  consent_dialog_body:
    "Пожалуйста, выберите, какие согласия вы предоставляете. По умолчанию оба пункта выключены.",
  consent_dialog_save: "Сохранить выбор",
  consents_save_error:
    "Не удалось сохранить согласия. Попробуйте ещё раз.",

  status_not_started: "Не начата",
  status_link_sent: "Ссылка отправлена",
  status_awaiting_confirmation: "Ожидает подтверждения",
  status_registration_confirmed: "Регистрация подтверждена",
  status_active_membership_confirmed: "Активное членство подтверждено",
  status_rejected: "Отклонено",
  status_needs_review: "Требует проверки",
};

export default ru;
export type Dictionary = typeof ru;
