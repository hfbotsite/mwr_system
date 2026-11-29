# GEO_ANALYTICS.md

Статус: **Approved** (MVP-015: интерактивная карта Евразии; табличная сегментация — MVP-011) · Источник: ТЗ §4.13 (Geo Analytics), §4.3 · Реализация: `app/api/v1/analytics.py` (geo-эндпоинты), `frontend/admin/src/app/geo/page.tsx` (MapLibre GL)
Связанные: COUNTRY_MANAGEMENT.md, AUDIENCE (admin), ТЗ стек (MapLibre GL)

## 1. Таблица (MVP-011)

- /analytics/audience by_country — пользователи по странам (D-004 справочник, 59 стран).

## 2. Карта (MVP-015)

- Страница **/geo** (меню «Geo-аналитика»; раздел убран из Reserved): интерактивная карта **Евразии** на MapLibre GL, offline — без внешних тайлов/шрифтов.
- Данные границ: Natural Earth 110m (public domain), фильтр Европа+Азия (83 страны), ассет `frontend/admin/public/geo/eurasia.json` (+ самохостинг воркера `maplibre-gl-worker.mjs` — Turbopack не отдаёт worker-чанк пакета; `setWorkerUrl` в коде; maplibre-gl запинен точно 6.20.0 — воркер-копия должна соответствовать версии пакета при обновлении).
- Ограничения покрытия (гейт MVP-015): 6 микрогосударств D-004 отсутствуют в Natural Earth 110m (AD, LI, MC, MT, SM, VA) — пользователи оттуда видны в агрегатах/поп-апе, но без фичи на карте; ~30 не-справочных стран Евразии отображаются с нулевой заливкой. Natural Earth 50m — в §4. Пользователи с country_code вне Евразии — в агрегатах API, на карте не отображаются. Агрегаты группируются по `upper(country_code)`, запись country_code нормализуется (strip+upper) во всех путях.
- `GET /analytics/geo/{code}/users` — без пагинации (unbounded); при росте объёмов — добавить limit, как в GET /users.
- **Хороплет**: интенсивность заливки страны = число пользователей (легенда 0 / 1+ / 10+ / 50+ / 200+).
- **Hover**: подсветка страны (рамка+прозрачность) и tooltip «Страна · пользователей: N».
- **Круги-бейджи** в центроидах стран с пользователями: размер = число (без текстовых глифов — полностью offline).
- **Клик по стране**: выделение (feature-state selected) + поп-ап-панель — название, ISO, количество и **перечень пользователей** (имя, email, статус, locale).
- Воркер/данные — статические ассеты того же origin; CSP `connect-src 'self'` не нарушается.

## 3. API и права

- `GET /api/v1/analytics/geo` — агрегаты {country_code → users}; permission **analytics:read** (owner/TM/analyst; analyst — только агрегаты, без ПД); TM — свой скоуп (тот же, что /analytics).
- `GET /api/v1/analytics/geo/{country_code}/users` — перечень пользователей страны (PII); permission **users:read**, скоуп D-018 interim (owner → все, TM → свои команды, как GET /users). Код страны регистронезависим (upper).
- UI: без users:read поп-ап показывает количество и пометку «список недоступен» (например, analyst).

## 4. Отложено

- Связка со статусами стран D-004 (Approved for Promotion подсветка границ), переход клика в фильтрованный список Users, provinces-уровень (Natural Earth 50m), кэш агрегатов.
