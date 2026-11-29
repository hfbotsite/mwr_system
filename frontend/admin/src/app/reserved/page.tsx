"use client";

import { useSearchParams } from "next/navigation";
import { Suspense } from "react";


function ReservedContent() {
  const params = useSearchParams();
  const section = params.get("section") ?? "Translations";

  return (
    <div className="space-y-3">
      <h1 className="text-xl font-semibold">{section} — раздел зарезервирован</h1>
      <p className="max-w-2xl text-sm text-muted-foreground">
        Этот раздел меню соответствует ТЗ §4.13 и будет реализован вместе с
        соответствующим модулем (Content Intelligence, кампании, аналитика и т.д. —
        см. IMPLEMENTATION_ROADMAP.md, порядок реализации D-007). Страница-заглушка
        существует, чтобы структура меню из 20 разделов оставалась стабильной.
      </p>
    </div>
  );
}

export default function ReservedPage() {
  return (
    <Suspense fallback={<div>Загрузка…</div>}>
      <ReservedContent />
    </Suspense>
  );
}
