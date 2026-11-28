# BUSINESS_MODEL.md

Статус: **Approved** (MVP-012: отражает реализованное) · Источник: ТЗ §2 · Реализация: три контура в коде (funnels/leads/teams/registrations)
Связанные: PROJECT_CHARTER §4, BUSINESS_REQUIREMENTS.md, LEAD_MANAGEMENT.md

## 1. Три контура (ТЗ §2)

1. **Customer Growth**: Travel Users → Membership Interest → Qualified Customer → Registration → Active Customer → Retention — воронка `customer` (10 стадий, MVP-003).
2. **Partner Growth**: Income Interest → Business Interest → Qualified Partner → Consultation → Registration → Onboarding → Active Partner — воронка `partner` (9 стадий).
3. **Team Growth**: Team Structure → Lead Distribution → Partner Activity → Customer Growth → Team Analytics → Development — команды (MVP-002) + /analytics/team.

## 2. Ключевой принцип

Один человек — одна запись (`users`) + Telegram-аккаунты + роли + намерения; переход Customer ↔ Partner не создаёт дублей и не теряет историю (инвариант AGENTS.md). История стадий — append-only.

## 3. Независимость от MWR Life

- Платформа — самостоятельный бренд (WTI, D-002a); компенсационная структура MWR Life НЕ моделируется (ТЗ §9.2, TEAM_HIERARCHY.md).
- Роли платформы — модель Доступа, не вознаграждений.
