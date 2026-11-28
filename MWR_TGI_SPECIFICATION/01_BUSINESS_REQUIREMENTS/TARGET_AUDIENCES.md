# TARGET_AUDIENCES.md

Статус: **Approved** (MVP-012: сегментация реализована в API) · Источник: ТЗ §1, §4.2 · Реализация: три сегмента (PROJECT_CHARTER §3), агрегаты `/analytics/audience`
Связанные: BUSINESS_REQUIREMENTS.md §1, USER_PERSONAS.md, INTENT_DETECTION.md

## 1. Сегменты (ТЗ §1)

| Сегмент | Интерес | Канал входа |
|---|---|---|
| **Travel Users** | отели, перелёты, круизы, предложения | travel-контент (маркетинговый контур) |
| **Travel Lifestyle** | регулярные путешествия, клубное членство, Life Experiences | membership-контент (коммерческий контур) |
| **Business Opportunity** | партнёрство, собственная сеть | партнёрский контур (раскрывается при интересе к доходу) |

## 2. Пять намерений (ТЗ §4.2)

Travel User · Club Membership · Passive Income · Business Opportunity · Personal Consultation — реализованы как справочник `intents` (MVP-005), самодекларация через бот/Mini App (D-010 interim: квалификация стадий — вручную).

## 3. Данные сегментации (реализовано MVP-009/011)

`GET /analytics/audience` (analytics:read): по странам (D-004 география), по языкам (RU/EN), по намерениям, по статусам регистрации, funnel reach. Скоупы: owner/analyst — глобально, TM — команда. ПД-детали — только в карточках (users:read + скоуп).

## 4. Отложено

- Life Experiences контент; когортная аналитика; interest-справочник (`interests` — придёт с контентом).
