/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch, usePermission } from "@/lib/api";

interface Lead {
  id: number;
  type: "personal" | "central";
  user_id: number | null;
  assigned_user_id: number | null;
  created_at: string;
}

export default function LeadsPage() {
  const [leads, setLeads] = useState<Lead[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [typeFilter, setTypeFilter] = useState("");
  const [newType, setNewType] = useState<"central" | "personal">("central");
  const [assigneeId, setAssigneeId] = useState("");
  const [assignTarget, setAssignTarget] = useState("");
  const canCreate = usePermission("leads:create");
  const canAssign = usePermission("leads:assign");

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (typeFilter) params.set("type", typeFilter);
      const data = await apiFetch<Lead[]>(`/api/v1/leads?${params.toString()}`);
      setLeads(data);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, [typeFilter]);

  useEffect(() => {
    void load();
  }, [load]);

  async function createLead() {
    try {
      const payload: Record<string, string | number> = { type: newType };
      if (newType === "personal") payload.assigned_user_id = Number(assigneeId);
      await apiFetch("/api/v1/leads", { method: "POST", body: JSON.stringify(payload) });
      setAssigneeId("");
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  async function assign(leadId: number) {
    try {
      await apiFetch(`/api/v1/leads/${leadId}/assign`, {
        method: "POST",
        body: JSON.stringify({ user_id: Number(assignTarget) }),
      });
      setAssignTarget("");
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Лиды (CRM)</h1>
      {error && <div className="text-destructive">{error}</div>}
      <div className="flex items-center gap-2 text-sm">
        <span>Тип:</span>
        <select
          className="rounded border px-2 py-1"
          value={typeFilter}
          onChange={(e) => setTypeFilter(e.target.value)}
        >
          <option value="">все</option>
          <option value="personal">personal</option>
          <option value="central">central</option>
        </select>
        <button className="rounded border px-2 py-1 hover:bg-accent" onClick={() => void load()}>
          Обновить
        </button>
      </div>

      {canCreate && (
        <div className="flex flex-wrap items-center gap-2 rounded border p-3 text-sm">
          <span>Новый лид:</span>
          <select className="rounded border px-2 py-1" value={newType} onChange={(e) => setNewType(e.target.value as "central" | "personal")}>
            <option value="central">central (в пул)</option>
            <option value="personal">personal (с ответственным)</option>
          </select>
          {newType === "personal" && (
            <input
              className="w-40 rounded border px-2 py-1"
              placeholder="ID партнёра"
              value={assigneeId}
              onChange={(e) => setAssigneeId(e.target.value)}
            />
          )}
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void createLead()}>
            Создать
          </button>
          <span className="text-xs text-muted-foreground">Personal требует ответственного с ролью partner/sales_manager (ТЗ §4.8)</span>
        </div>
      )}

      {leads && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Тип</th>
              <th className="py-2">Пользователь</th>
              <th className="py-2">Ответственный</th>
              <th className="py-2">Создан</th>
              {canAssign && <th className="py-2">Действия</th>}
            </tr>
          </thead>
          <tbody>
            {leads.map((l) => (
              <tr key={l.id} className="border-b">
                <td className="py-2">{l.id}</td>
                <td className="py-2">{l.type}</td>
                <td className="py-2">{l.user_id ?? "—"}</td>
                <td className="py-2">{l.assigned_user_id ?? (l.type === "central" ? "пул" : "—")}</td>
                <td className="py-2">{l.created_at.slice(0, 19).replace("T", " ")}</td>
                {canAssign && (
                  <td className="py-2">
                    {l.type === "central" && (
                      <div className="flex items-center gap-1">
                        <input
                          className="w-24 rounded border px-1 py-0.5"
                          placeholder="ID пользователя"
                          value={assignTarget}
                          onChange={(e) => setAssignTarget(e.target.value)}
                        />
                        <button
                          className="rounded-full bg-primary px-2 py-0.5 text-primary-foreground hover:bg-primary/90"
                          onClick={() => void assign(l.id)}
                        >
                          Назначить
                        </button>
                      </div>
                    )}
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
      )}
    </div>
  );
}
