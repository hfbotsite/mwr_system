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

interface AudienceChannel {
  channel_id: number;
  code: string;
  language: string | null;
  subscribers: number | null;
}

interface AudienceSummary {
  bot_users: number;
  qualified_leads: number;
  telegram_available: boolean;
  telegram_error: string | null;
  channels: AudienceChannel[];
}

export default function LeadsPage() {
  const [leads, setLeads] = useState<Lead[] | null>(null);
  // Audience categories (D-035): hidden without analytics:read.
  const [audience, setAudience] = useState<AudienceSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  // «Нераспределённые» = central + no assignee (D-038: the Central-пул
  // dashboard tile links here with ?pool=central-unassigned).
  const [typeFilter, setTypeFilter] = useState("");
  // D-040: the teams overview deep-links here with ?assigned=<user_id>
  // to show one member's personal leads.
  const [assignedFilter, setAssignedFilter] = useState<number | null>(null);
  const [newType, setNewType] = useState<"central" | "personal">("central");
  const [assigneeId, setAssigneeId] = useState("");
  const [assignTarget, setAssignTarget] = useState("");
  const unassignedOnly = typeFilter === "central_unassigned";
  const canCreate = usePermission("leads:create");
  const canAssign = usePermission("leads:assign");

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (typeFilter === "central_unassigned") {
        params.set("type", "central");
      } else if (typeFilter) {
        params.set("type", typeFilter);
      }
      const data = await apiFetch<Lead[]>(`/api/v1/leads?${params.toString()}`);
      setLeads(
        (unassignedOnly
          ? data.filter((l) => l.assigned_user_id === null)
          : data
        ).filter(
          (l) => assignedFilter === null || l.assigned_user_id === assignedFilter,
        ),
      );
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, [typeFilter, assignedFilter]);

  useEffect(() => {
    // Deep links: Central-пул tile (D-038) and teams overview member
    // counters (D-040).
    const params = new URLSearchParams(window.location.search);
    const pool = params.get("pool");
    if (pool === "central-unassigned") {
      setTypeFilter("central_unassigned");
    }
    const assigned = params.get("assigned");
    if (assigned !== null && /^\d+$/.test(assigned)) {
      setAssignedFilter(Number(assigned));
    }
    const type = params.get("type");
    if (type === "personal" || type === "central") {
      setTypeFilter(type);
    }
  }, []);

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

  // Audience categories (D-035): hidden without analytics:read.
  useEffect(() => {
    apiFetch<AudienceSummary>("/api/v1/analytics/acquisition")
      .then(setAudience)
      .catch(() => setAudience(null));
  }, []);

  return (
    <div className="space-y-4">
      {/* Аудитория (D-035): Channel Audience / Bot Users / Qualified Leads. */}
      {audience && (
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Аудитория</h2>
          {audience.telegram_error && (
            <div className="mb-2 text-xs text-muted-foreground">
              {audience.telegram_error}
            </div>
          )}
          <div className="grid grid-cols-2 gap-4 lg:grid-cols-3">
            {audience.channels.map((c) => (
              <div key={c.channel_id} className="rounded-lg border p-3">
                <div className="text-sm font-medium">
                  {c.code}
                  {c.language && (
                    <span className="ml-1 text-xs text-muted-foreground">
                      ({c.language})
                    </span>
                  )}
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  Аудитория канала
                </div>
                <div className="text-2xl font-bold">
                  {c.subscribers === null ? "н/д" : c.subscribers}
                </div>
              </div>
            ))}
            <div className="rounded-lg border p-3">
              <div className="text-2xl font-bold text-primary">
                {audience.bot_users}
              </div>
              <div className="text-sm text-muted-foreground">
                Bot Users — запустили бота
              </div>
            </div>
            <div className="rounded-lg border p-3">
              <div className="text-2xl font-bold text-primary">
                {audience.qualified_leads}
              </div>
              <div className="text-sm text-muted-foreground">
                Qualified Leads — зафиксировали интерес
              </div>
            </div>
          </div>
        </div>
      )}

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
          <option value="central_unassigned">central (нераспределённые)</option>
        </select>
        {assignedFilter !== null && (
          <span className="rounded bg-primary/10 px-2 py-0.5 text-xs text-primary">
            участник #{assignedFilter}{" "}
            <button
              className="text-destructive"
              title="Снять фильтр по участнику"
              onClick={() => setAssignedFilter(null)}
            >
              ✕
            </button>
          </span>
        )}
        <label className="flex items-center gap-1 text-xs">
          <input
            type="checkbox"
            checked={unassignedOnly}
            onChange={(e) =>
              setTypeFilter(e.target.checked ? "central_unassigned" : "")
            }
          />
          только нераспределённые
        </label>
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
