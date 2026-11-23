# GLOSSARY

Статус: Draft · Источник: ТЗ §1–§7

| Термин | Определение |
|---|---|
| **TGI / Travel Growth Intelligence** | Название платформы: независимая международная travel-маркетинговая платформа |
| **Independent (бренд)** | Самостоятельный бренд, не имитирующий официальный ресурс MWR Life / Travel Advantage |
| **MWR Life / Travel Advantage** | Компания-партнёр и продукт (клуб путешествий); платформа — независимый дистрибьютор |
| **Independent Distributor** | Обязательная приписка + логотип под материалами (правила: `10_COMPLIANCE/BRAND_USAGE_RULES.md`) |
| **Маркетинговый контур** | Привлекает людей, рассказывает о путешествиях, формирует доверие (входной интерес холодной аудитории) — ТЗ, разделение контуров |
| **Коммерческий контур** | Объясняет условия членства, стоимость, преимущества и ограничения. Источник ценовой информации — только разрешённые материалы компании (статус — D-014/decision pending в DECISION_LOG) |
| **Партнёрский контур** | Работа с людьми, заинтересованными в распространении продукта и построении собственной команды; раскрывается отдельно, при проявленном интересе |
| **Контур (Growth Loop)** | Бизнес-модель платформы из трёх контуров: Customer Growth, Partner Growth, Team Growth (не путать с маркетинговым/коммерческим/партнёрским контурами выше) |
| **Router Bot** | Единый Telegram-бот: регистрация, язык, страна, источник, маршрутизация, связь с CRM и Mini App |
| **Mini App** | Telegram Mini App — интерфейс пользователя внутри Telegram (входит в MVP) |
| **Web Admin** | Веб-панель управления и аналитики (20 разделов) |
| **Намерение (Intent)** | Один из 5 типов: Travel User, Club Membership, Passive Income, Business Opportunity, Personal Consultation |
| **Квалификация** | Подтверждение заинтересованности лида по критериям намерения; только через наблюдаемые события бота/Mini App (D-010) |
| **Customer Funnel** | Воронка из 10 стадий: Visitor → … → Retained Customer (ТЗ §4.6) |
| **Partner Funnel** | Воронка из 9 стадий: Income Interested → … → Active Partner (ТЗ §4.7) |
| **Personal Lead** | Лид, принадлежащий конкретному партнёру; доступен партнёру, Owner и Team Manager назначенной команды; не переназначается автоматически без основания |
| **Central Lead** | Лид из общих рекламных кампаний; попадает в общий пул, распределяется вручную или по правилам; всегда имеет ответственного |
| **Hybrid Team** | Модель: партнёры работают со своими лидами, руководитель управляет пулом и видит аналитику команды |
| **Team Hierarchy** | Логическая модель доступа (Owner → Team Manager → Partners); НЕ структура компенсационного плана MWR Life |
| **Sales Manager** | Роль с доступом «назначенные лиды»; работает в рамках команды, вне иерархии Owner→Team Manager→Partner (матрица доступа — ROLES_AND_PERMISSIONS.md) |
| **Наставник (Mentor)** | Опытный партнёр, назначаемый партнёру на этапе Partner Onboarding; закрепление фиксируется в CRM (модель — TEAM_HIERARCHY.md) |
| **Active Partner** | Партнёр с наблюдаемой активностью за конфигурируемый период (критерий — D-011); до подтверждения — Registered Partner |
| **Ручная верификация (Manual Registration)** | Статусы Not Started → Link Sent → Awaiting Confirmation → Registration Confirmed → Active Membership Confirmed (± Rejected / Needs Review) — только человеком; маппинг на стадии воронки — BUSINESS_REQUIREMENTS §2 |
| **Content Intelligence** | Автономный контентный конвейер: мониторинг → извлечение → классификация → проверка фактов/прав → перевод → генерация → публикация → фидбек |
| **Auto Publish / Conditional Publish / Manual Review** | Три режима публикации материалов |
| **Publication Gate** | Обязательная проверка перед публикацией (права, бренд, факты, согласования) |
| **Platform Identity** | Самостоятельное название/дизайн/домен/favicon без логотипов компаний |
| **Approved Company References** | Отдельные разрешённые блоки с формулировками и логотипами по правилам |
| **Guest Pass** | Гостевой доступ к клубу; в ТЗ противоречие — по умолчанию исключён (DECISION_LOG D-003) |
| **Consent (Согласие)** | Зафиксированное согласие пользователя на маркетинговые коммуникации; с историей и возможностью отзыва |
| **initData** | Подписанные Telegram-данные авторизации Mini App; проверяются только на сервере |
| **RBAC** | Ролевая модель доступа: Owner, Team Manager, Partner, Sales Manager, Content Manager, Analyst, Viewer |
| **Атрибуция (Attribution)** | Идентификаторы ссылки (source, campaign, ad group, creative, language, destination funnel); first/last touch |
| **MWR Approval** | Статус согласования материалов с MWR Life; текущее значение — Unknown |
| **AI Orchestration Layer** | Общий слой AI-функций; 8 логических агентов (Intent, Qualification, Content, Translation, Fact-check, Compliance, Analytics, Team Growth) — не отдельные сервисы |
| **AI Guardrails** | Запреты AI и обязательное журналирование каждого AI-ответа |
