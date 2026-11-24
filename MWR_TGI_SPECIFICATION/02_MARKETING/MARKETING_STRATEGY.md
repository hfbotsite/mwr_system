# MARKETING_STRATEGY.md

Статус: **Approved** (MVP-012) · Источник: ТЗ §4.3 + решения D-004/D-015/D-016 · Реализация: share links (MVP-004), touch events, /analytics/campaigns
Связанные: TRAFFIC_SOURCES.md, ATTRIBUTION_MODEL.md, CAMPAIGN_ANALYTICS.md, COUNTRY_MANAGEMENT.md

## 1. Принципы (ТЗ, PROJECT_CHARTER §2)

- Холодной аудитории — путешествия (маркетинговый контур); членство — следом (коммерческий); партнёрство — при интересе к доходу (партнёрский). Не продавать МЛМ с первого контакта.
- Organic + Paid; география D-004 (59 стран approved_for_promotion).

## 2. Механика (реализовано)

- Каждая публикация ведёт в бота через share link с полным набором идентификаторов (source/campaign/ad_group/creative/language/destination funnel + ref — D-015).
- Касания (touch events) → лиды (partner → Personal, иначе Central — D-015a) → верификация/воронки.
- Performance Feedback: /analytics/campaigns (touches/leads/registered/cost по валютам — D-013 interim).

## 3. Отложено

- Платные креативы как сущности, API рекламных платформ, spend-агрегация не-ссылочного уровня — CAMPAIGN_MANAGEMENT.md.
