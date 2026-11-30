"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface TranslationRow {
  id: number;
  content_item_id: number;
  language: string;
  title: string;
  body_text: string;
  status: string;
  item_title: string;
}

const STATUS_RU: Record<string, string> = {
  draft: "черновик (на проверке)",
  ready: "готов к публикации",
};

export default function TranslationsPage() {
  const [rows, setRows] = useState<TranslationRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    apiFetch<{ items: TranslationRow[] }>("/api/v1/content/translations")
      .then((d) => {
        setRows(d.items);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "ошибка"));
  }, []);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">AI-генерация и переводы</h1>
      <p className="max-w-3xl text-sm text-muted-foreground">
        Черновики AI-перевода создаются двумя путями: кнопкой «AI-перевод»
        в Студии контента — и <b>автоматически при одобрении публикации</b>
        (для материала создаётся черновик второго языка пары ru↔en, если
        перевода ещё нет). Перед сохранением модель проходит проверку
        фактических условий (ТЗ §7.2-12): числа, даты и цены переносятся
        1:1 — черновик, потерявший значения, отклоняется. Публикация берёт
        текст перевода только в статусе ready.
      </p>
      {error && <div className="text-destructive">{error}</div>}
      {rows && (
        <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="p-3">Материал</th>
                <th className="p-3">Заголовок перевода</th>
                <th className="p-3">Язык</th>
                <th className="p-3">Статус</th>
              </tr>
            </thead>
            <tbody>
              {rows.map((t) => (
                <tr key={t.id} className="border-b">
                  <td className="p-3">
                    <Link
                      href="/studio"
                      className="font-medium hover:text-primary"
                    >
                      {t.item_title}
                    </Link>
                  </td>
                  <td className="p-3">{t.title}</td>
                  <td className="p-3 uppercase">{t.language}</td>
                  <td className="p-3" title="draft — на проверке человеком; ready — готов к публикации (публикация использует только ready)">{STATUS_RU[t.status] ?? t.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
