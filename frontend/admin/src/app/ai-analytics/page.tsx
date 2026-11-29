"use client";

import { useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface AiResultRow {
  id: number;
  task_type: string;
  user_id: number | null;
  input_text: string | null;
  output_json: string | null;
  model: string;
  confidence: number | null;
  duration_ms: number | null;
  blocked_reason: string | null;
  review_status: string | null;
  created_at: string;
}

export default function AiAnalyticsPage() {
  const [results, setResults] = useState<AiResultRow[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const ownerOnly = usePermission("roles:assign"); // owner

  useEffect(() => {
    if (!ownerOnly) return;
    apiFetch<{ items: AiResultRow[] }>("/api/v1/ai/results")
      .then((d) => setResults(d.items))
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, [ownerOnly]);

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">AI-аналитика</h1>
      {!ownerOnly && (
        <div className="rounded-lg border p-4 text-sm text-muted-foreground">
          Детальный журнал AI (включая свободный текст пользователей) доступен
          только владельцу (owner). Агрегированная статистика — в разделе
          Compliance.
        </div>
      )}
      {ownerOnly && error && <div className="text-destructive">{error}</div>}
      {ownerOnly && results && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Задача</th>
              <th className="py-2">Модель</th>
              <th className="py-2">Уверенность</th>
              <th className="py-2">Проверка</th>
              <th className="py-2">Вход (усечено)</th>
              <th className="py-2">Создано</th>
            </tr>
          </thead>
          <tbody>
            {results.map((r) => (
              <tr key={r.id} className="border-b">
                <td className="py-2">{r.id}</td>
                <td className="py-2">{r.task_type}</td>
                <td className="py-2">{r.model}</td>
                <td className="py-2">{r.confidence ?? "—"}</td>
                <td className="py-2">{r.review_status ?? "—"}</td>
                <td className="py-2 max-w-xs truncate">{r.input_text ?? "—"}</td>
                <td className="py-2">{r.created_at.slice(0, 19).replace("T", " ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      <div className="text-xs text-muted-foreground">
        Инвариант: AI предлагает — решение всегда за человеком (AI_GUARDRAILS.md).
      </div>
    </div>
  );
}
