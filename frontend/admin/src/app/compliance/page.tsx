"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface MediaAsset {
  id: number;
  content_item_id: number | null;
  file_key: string;
  rights_status: string;
  rights_note: string | null;
}

interface Publication {
  id: number;
  content_item_id: number;
  mode: string;
  status: string;
  blocked_reason: string | null;
}

interface AiStats {
  total: number;
  by_task_type: Record<string, number>;
  by_review_status: Record<string, number>;
}

export default function CompliancePage() {
  const [media, setMedia] = useState<MediaAsset[] | null>(null);
  const [blocked, setBlocked] = useState<Publication[] | null>(null);
  const [ai, setAi] = useState<AiStats | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<MediaAsset[]>("/api/v1/media/assets"),
      apiFetch<{ items: Publication[]; total: number }>(
        "/api/v1/content/publications?status=blocked",
      ),
      apiFetch<AiStats>("/api/v1/ai/stats"),
    ])
      .then(([m, b, a]) => {
        setMedia(m);
        setBlocked(b.items);
        setAi(a);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, []);

  if (error) return <div className="text-destructive">{error}</div>;

  const rightsCount = (status: string) =>
    (media ?? []).filter((m) => m.rights_status === status).length;

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Compliance</h1>
      <div className="text-sm text-muted-foreground">
        Гейты публикаций, реестр прав на медиа, журнал AI (ТЗ §4.15, PUBLICATION_GATES.md).
      </div>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Медиа-права</h2>
        <div className="mb-2 text-sm">
          confirmed: {rightsCount("confirmed")} · unknown: {rightsCount("unknown")} ·
          denied: {rightsCount("denied")}
        </div>
        <Table
          head={["ID", "Материал", "Файл", "Права", "Основание"]}
          rows={(media ?? []).map((m) => [
            m.id,
            m.content_item_id ?? "—",
            m.file_key,
            m.rights_status,
            m.rights_note ?? "—",
          ])}
        />
        <div className="mt-2 text-xs text-muted-foreground">
          Публикация материала с медиа без confirmed прав блокируется в режиме auto
          (PUBLICATION_GATES.md).
        </div>
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Заблокированные публикации</h2>
        <Table
          head={["ID", "Материал", "Режим", "Причина блокировки"]}
          rows={(blocked ?? []).map((p) => [
            p.id,
            p.content_item_id,
            p.mode,
            p.blocked_reason ?? "—",
          ])}
        />
        <div className="mt-2 text-xs text-muted-foreground">
          Income claims / отсутствие приписки → только Manual Review (ТЗ §4.11).
        </div>
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">AI-журнал (агрегат)</h2>
        <div className="text-sm">Всего вызовов: {ai?.total ?? 0}</div>
        <Table
          head={["Тип задачи", "Вызовов"]}
          rows={Object.entries(ai?.by_task_type ?? {})}
        />
      </section>
    </div>
  );
}

function Table({ head, rows }: { head: string[]; rows: (string | number)[][] }) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          {head.map((h) => (
            <th key={h} className="py-2">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-b">
            {r.map((c, j) => (
              <td key={j} className="py-2">
                {c}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}
