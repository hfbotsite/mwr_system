"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface StageHistory {
  id: number;
  funnel_type: string;
  stage_code: string;
  entered_at: string;
  note: string | null;
}

interface Stage {
  code: string;
  position: number;
  name_ru: string;
}

export default function FunnelsPage() {
  const [type, setType] = useState<"customer" | "partner">("customer");
  const [userId, setUserId] = useState("");
  const [history, setHistory] = useState<StageHistory[] | null>(null);
  const [stages, setStages] = useState<Stage[]>([]);
  const [stageCode, setStageCode] = useState("");
  const [note, setNote] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const canWrite = usePermission("funnel:write");

  const loadHistory = useCallback(async (uid: string, ftype: string) => {
    try {
      setHistory(await apiFetch<StageHistory[]>(`/api/v1/users/${uid}/funnel/${ftype}`));
      setError(null);
    } catch (e) {
      setHistory(null);
      setError(e instanceof Error ? e.message : "error");
    }
  }, []);

  useEffect(() => {
    apiFetch<Stage[]>(`/api/v1/funnels/${type}/stages`)
      .then((rows) => {
        setStages(rows);
        setStageCode(rows[0]?.code ?? "");
      })
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, [type]);

  async function addStage() {
    if (!userId) return;
    try {
      await apiFetch(`/api/v1/users/${userId}/funnel/${type}/stages`, {
        method: "POST",
        body: JSON.stringify({ stage_code: stageCode, note: note || undefined }),
      });
      setNote("");
      setMessage("Стадия добавлена (append-only)");
      await loadHistory(userId, type);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">
        Воронка: {type === "customer" ? "Customer (10 стадий)" : "Partner (9 стадий)"}
      </h1>
      <div className="flex flex-wrap items-center gap-2 text-sm">
        <select className="rounded border px-2 py-1" value={type} onChange={(e) => setType(e.target.value as "customer" | "partner")}>
          <option value="customer">customer</option>
          <option value="partner">partner</option>
        </select>
        <input
          className="w-32 rounded border px-2 py-1"
          placeholder="ID пользователя"
          value={userId}
          onChange={(e) => setUserId(e.target.value)}
        />
        <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void loadHistory(userId, type)}>
          Показать историю
        </button>
      </div>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}
      {history && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Стадия</th>
              <th className="py-2">Комментарий</th>
              <th className="py-2">Дата</th>
            </tr>
          </thead>
          <tbody>
            {history.map((h) => (
              <tr key={h.id} className="border-b">
                <td className="py-2">{h.id}</td>
                <td className="py-2">{h.stage_code}</td>
                <td className="py-2">{h.note ?? "—"}</td>
                <td className="py-2">{h.entered_at.slice(0, 19).replace("T", " ")}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {userId && canWrite && (
        <div className="flex flex-wrap items-center gap-2 rounded border p-3 text-sm">
          <span>Новая стадия:</span>
          <select className="rounded border px-2 py-1" value={stageCode} onChange={(e) => setStageCode(e.target.value)}>
            {stages.map((s) => (
              <option key={s.code} value={s.code}>
                {s.position}. {s.name_ru} ({s.code})
              </option>
            ))}
          </select>
          <input
            className="w-56 rounded border px-2 py-1"
            placeholder="Комментарий (необязательно)"
            value={note}
            onChange={(e) => setNote(e.target.value)}
          />
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void addStage()}>
            Добавить (append-only)
          </button>
        </div>
      )}
    </div>
  );
}
