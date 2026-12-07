# PUBLICATION_GATES.md

Статус: **Approved** (MVP-008/010) · Источник: ТЗ §4.11 (Rights & Compliance gate), §4.15 · Реализация: `app/services/content.py::run_gates`
Связанные: MEDIA_RIGHTS.md, INCOME_CLAIMS.md, BRAND_USAGE_RULES.md, AUTO_PUBLISHING.md

## 1. Гейты перед публикацией (`run_gates`)

| Гейт | Проверка | auto | conditional | manual_review |
|---|---|---|---|---|
| Income claims | keyword-scan RU/EN | блок | блок | pending (разрешено) |
| Attribution | Independent Distributor / «независим(ый|ым) дистрибьютор» в тексте | блок при отсутствии | блок при отсутствии | pending |
| Media rights | все медиа = confirmed | блок при отсутствии | pending | pending |

## 2. Режимы (ТЗ §4.11)

- **Auto Publish**: только при всех пройденных гейтах → `approved` → бот доставляет.
- **Conditional**: pending + обязательный approve (`content:publish`).
- **Manual Review**: pending всегда — обзор и решение человеком.

## 3. Инварианты

- blocked/rejected остаются в аудите, пока владелец не удалит материал (D-050: удаление стирает материал со всеми его публикациями); повторная отправка — только доставленного поста (`/resend`), failed-доставка повторно в очередь не ставится (D-050).
- Приписка Independent Distributor + логотип — обязательный гейт каналов; логотип появляется при деплое брендинга (до этого — только текстовые нейтральные материалы без компаний).
