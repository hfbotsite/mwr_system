# MEDIA_RIGHTS.md

Статус: **Approved** (MVP-008/010 — реестр; см. также MEDIA_LIBRARY.md) · Источник: ТЗ §4.15 п.5/8 · Реализация: `media_assets.rights_status` + гейт media rights
Связанные: MEDIA_LIBRARY.md, PUBLICATION_GATES.md, COMPLIANCE_POLICY.md

## 1. Правила (инвариант 5 AGENTS.md; ТЗ §4.15 п.5/8)

1. Никакой публикации без подтверждённых прав на медиа.
2. Публичность официальной публикации ≠ разрешение копировать/распространять.
3. Значения `rights_status`: **unknown** (по умолчанию — «прав не подтверждено»), **confirmed** (основание в rights_note), **denied**.
4. Материал с медиа не в `confirmed` → auto-публикация блокируется (гейт media rights, PUBLICATION_GATES.md).

## 2. Отложено

- Загрузка файлов в S3 через API; автопроверка лицензий; связка переводов с медиа.
