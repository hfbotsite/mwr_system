/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch, usePermission } from "@/lib/api";

interface FunnelStage {
  code: string;
  name_ru: string | null;
  position: number;
}

interface Lead {
  id: number;
  type: "personal" | "central";
  user_id: number | null;
  user_name?: string | null;
  // D-075: the person's language and country (from the bot onboarding).
  user_locale?: string | null;
  user_country_name?: string | null;
  // D-052: interests chosen in the bot and an open consultation request.
  interests?: string[];
  consultation_open?: boolean;
  // D-066: the answers to the bot survey (every question).
  survey?: { question: string; answer: string }[];
  // D-068: pressed «Изучить подробности» in the bot.
  channel_subscribed?: boolean;
  telegram_username?: string | null;
  email?: string | null;
  phone?: string | null;
  stage_code?: string | null;
  stage_name_ru?: string | null;
  source?: string | null;
  source_campaign?: string | null;
  created_by?: number | null;
  qualified?: boolean;
  qualification_basis?: string | null;
  assigned_user_id: number | null;
  assigned_user_name?: string | null;
  assigned_user_teams?: string[];
  created_at: string;
}

type Period = 7 | 30 | 0;
const PERIODS: { value: Period; label: string }[] = [
  { value: 7, label: "7 дней" },
  { value: 30, label: "30 дней" },
  { value: 0, label: "за всё время" },
];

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
  function toggleSelected(id: number) {
    setSelected((prev) => {
      const next = new Set(prev);
      if (next.has(id)) next.delete(id);
      else next.add(id);
      return next;
    });
  }

  async function bulkAssign() {
    if (!bulkTarget || selected.size === 0) return;
    setBulkBusy(true);
    let ok = 0;
    const failed: number[] = [];
    // D-073: selected leads that cannot be assigned (personal or already
    // assigned) are skipped — they are selectable for deletion only.
    const assignable = [...selected].filter((id) => {
      const lead = leads?.find((x) => x.id === id);
      return !!lead && lead.type === "central" && lead.assigned_user_id === null;
    });
    for (const id of assignable) {
      try {
        await apiFetch(`/api/v1/leads/${id}/assign`, {
          method: "POST",
          body: JSON.stringify({ user_id: Number(bulkTarget) }),
        });
        ok += 1;
      } catch {
        failed.push(id);
      }
    }
    setBulkBusy(false);
    setSelected(new Set());
    setMessage(
      failed.length === 0
        ? `Назначено лидов: ${ok}`
        : `Назначено: ${ok}; не удалось: ${failed.length} (Ids: ${failed.join(", ")})`,
    );
    setError(null);
    await load();
  }

  async function changeStage(lead: Lead, stageCode: string) {
    if (!lead.user_id || !stageCode) return;
    try {
      await apiFetch(`/api/v1/users/${lead.user_id}/funnel/customer/stages`, {
        method: "POST",
        body: JSON.stringify({ stage_code: stageCode }),
      });
      setMessage(`Стадия обновлена: ${stageCode}`);
      setError(null);
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  async function returnToPool(leadId: number) {
    if (!window.confirm("Вернуть лид в общий пул (central)?")) return;
    try {
      await apiFetch(`/api/v1/leads/${leadId}/to-pool`, { method: "POST" });
      setMessage("Лид возвращён в пул");
      setError(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  // D-073: the selected leads are deleted in one action.
  async function bulkDelete() {
    if (selected.size === 0) return;
    if (
      !window.confirm(
        `Удалить выбранные лиды (${selected.size})? Записи будут удалены без возможности восстановления. Ответы и консультации этих людей сохраняются.`,
      )
    )
      return;
    setBulkBusy(true);
    try {
      const result = await apiFetch<{ deleted: number; missing: number }>(
        "/api/v1/leads/bulk-delete",
        { method: "POST", body: JSON.stringify({ ids: [...selected] }) },
      );
      setMessage(
        result.missing > 0
          ? `Удалено лидов: ${result.deleted}; не найдено или вне доступа: ${result.missing}`
          : `Удалено лидов: ${result.deleted}`,
      );
      setError(null);
      setSelected(new Set());
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
    setBulkBusy(false);
  }

  // D-071: the lead record is removed for good; the person's own data stays.
  async function deleteLead(lead: Lead) {
    if (
      !window.confirm(
        "Удалить лид? Запись лида будет удалена без возможности восстановления. Ответы и консультации этого человека сохраняются.",
      )
    )
      return;
    try {
      await apiFetch(`/api/v1/leads/${lead.id}`, { method: "DELETE" });
      setSelected((prev) => {
        const next = new Set(prev);
        next.delete(lead.id);
        return next;
      });
      setMessage("Лид удалён");
      setError(null);
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  // Audience categories (D-035): hidden without analytics:read.
  const [audience, setAudience] = useState<AudienceSummary | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  // «Нераспределённые» = central + no assignee (D-038: the Central-пул
  // dashboard tile links here with ?pool=central-unassigned).
  const [typeFilter, setTypeFilter] = useState("");
  // D-040: the teams overview deep-links here with ?assigned=<user_id>
  // to show one member's personal leads.
  const [assignedFilter, setAssignedFilter] = useState<number | null>(null);
  // D-041: responsible/team/period filters (client-side — the list is
  // scoped server-side; filters only shape the presentation).
  const [teamFilter, setTeamFilter] = useState("");
  const [period, setPeriod] = useState<Period>(0);
  // D-042 B6: bulk assignment of central leads (per-row checkboxes).
  const [selected, setSelected] = useState<Set<number>>(new Set());
  const [bulkTarget, setBulkTarget] = useState("");
  const [bulkBusy, setBulkBusy] = useState(false);
  // D-042 B7: customer funnel stages for the inline stage change
  // (hidden without funnel:read).
  const [stages, setStages] = useState<FunnelStage[]>([]);
  const canWriteFunnel = usePermission("funnel:write");
  const canReadFunnel = usePermission("funnel:read");
  const [newType, setNewType] = useState<"central" | "personal">("central");
  const [assigneeId, setAssigneeId] = useState("");
  // The curator chosen in a row is kept per lead: one shared value showed
  // the same choice in every row at once.
  const [assignTargets, setAssignTargets] = useState<Record<number, string>>({});
  // Owner request 09.12.2026: the curator is chosen from a list — the
  // owner, the team managers and the partners — instead of a user id.
  const [curators, setCurators] = useState<{ id: number; label: string; role: string }[]>([]);
  const unassignedOnly = typeFilter === "central_unassigned";
  const canCreate = usePermission("leads:create");
  const canAssign = usePermission("leads:assign");
  const canDelete = usePermission("leads:delete");

  useEffect(() => {
    if (!canAssign) return;
    const ROLE_NAME: Record<string, string> = {
      owner: "владелец",
      team_manager: "руководитель команды",
      partner: "партнёр",
    };
    const ROLE_ORDER = ["owner", "team_manager", "partner"];
    apiFetch<{
      items: {
        id: number;
        display_name: string | null;
        email: string | null;
        telegram_username?: string | null;
        roles: string[];
      }[];
    }>("/api/v1/users?limit=200")
      .then((r) =>
        setCurators(
          r.items
            .map((u) => ({
              id: u.id,
              label:
                u.display_name ??
                (u.telegram_username
                  ? `@${u.telegram_username}`
                  : (u.email ?? `Участник #${u.id}`)),
              role: ROLE_ORDER.find((code) => u.roles.includes(code)) ?? "",
            }))
            .filter((u) => u.role !== "")
            .sort(
              (a, b) =>
                ROLE_ORDER.indexOf(a.role) - ROLE_ORDER.indexOf(b.role) ||
                a.label.localeCompare(b.label, "ru"),
            )
            .map((u) => ({ ...u, role: ROLE_NAME[u.role] })),
        ),
      )
      .catch(() => setCurators([]));
  }, [canAssign]);

  const load = useCallback(async () => {
    try {
      const params = new URLSearchParams();
      if (typeFilter === "central_unassigned") {
        params.set("type", "central");
      } else if (typeFilter) {
        params.set("type", typeFilter);
      }
      const data = await apiFetch<Lead[]>(`/api/v1/leads?${params.toString()}`);
      const cutoff =
        period > 0
          ? new Date(Date.now() - period * 86400000).getTime()
          : null;
      setLeads(
        (unassignedOnly
          ? data.filter((l) => l.assigned_user_id === null)
          : data
        )
          .filter(
            (l) =>
              assignedFilter === null ||
              l.assigned_user_id === assignedFilter,
          )
          .filter(
            (l) => !teamFilter || (l.assigned_user_teams ?? []).includes(teamFilter),
          )
          .filter((l) => {
            if (cutoff === null) return true;
            const t = new Date(l.created_at).getTime();
            return !Number.isNaN(t) && t >= cutoff;
          }),
      );
      setError(null);
      // Stale selections (rows hidden by new filters) must not be bulk-
      // assigned invisibly — server revalidates anyway.
      setSelected(new Set());
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, [typeFilter, assignedFilter, teamFilter, period]);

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
        body: JSON.stringify({ user_id: Number(assignTargets[leadId]) }),
      });
      setAssignTargets((prev) => {
        const next = { ...prev };
        delete next[leadId];
        return next;
      });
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

  // Customer funnel stages (D-042 B7).
  useEffect(() => {
    if (!canReadFunnel) return;
    apiFetch<FunnelStage[]>("/api/v1/funnels/customer/stages")
      .then((rows) => setStages([...rows].sort((a, b) => a.position - b.position)))
      .catch(() => setStages([]));
  }, [canReadFunnel]);

  return (
    <div className="space-y-4">
      {/* Аудитория (D-035): перенесена с Дашборда (D-041, owner request) —
          Channel Audience / Bot Users / Qualified Leads в один ряд. */}
      {audience && (
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Аудитория</h2>
          {audience.telegram_error && (
            <div className="mb-2 text-xs text-muted-foreground">
              {audience.telegram_error}
            </div>
          )}
          <div className="flex flex-wrap items-stretch gap-4">
            <div className="min-w-56 flex-1 rounded-lg border p-3">
              <table className="w-full text-sm">
                <thead>
                  <tr className="border-b text-left text-muted-foreground">
                    <th className="py-2">Канал</th>
                    <th className="py-2 text-right">Аудитория канала</th>
                  </tr>
                </thead>
                <tbody>
                  {audience.channels.map((c) => (
                    <tr key={c.channel_id} className="border-b">
                      <td className="py-2 font-medium">
                        {c.code}
                        {c.language && (
                          <span className="ml-1 text-xs text-muted-foreground">
                            ({c.language})
                          </span>
                        )}
                      </td>
                      <td className="py-2 text-right">
                        {c.subscribers === null ? "н/д" : c.subscribers}
                      </td>
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
            <div className="min-w-44 flex-1 rounded-lg border p-3">
              <div className="text-3xl font-bold text-primary">
                {audience.bot_users}
              </div>
              <div className="text-sm text-muted-foreground">
                Bot Users — запустили бота
              </div>
            </div>
            <div className="min-w-44 flex-1 rounded-lg border p-3">
              <div className="text-3xl font-bold text-primary">
                {audience.qualified_leads}
              </div>
              <div className="text-sm text-muted-foreground">
                Qualified Leads — зафиксировали интерес
              </div>
            </div>
          </div>
        </div>
      )}

      {/* D-041: summary strip over the FILTERED rows (period included). */}
      {leads && (
        <div className="grid grid-cols-2 gap-3 sm:grid-cols-5">
          {[
            { label: "Всего", value: leads.length },
            {
              label: "Personal",
              value: leads.filter((l) => l.type === "personal").length,
            },
            {
              label: "Central",
              value: leads.filter((l) => l.type === "central").length,
            },
            {
              label: "Нераспределено",
              value: leads.filter(
                (l) => l.type === "central" && l.assigned_user_id === null,
              ).length,
            },
          ].map((card) => (
            <div key={card.label} className="rounded-lg border bg-card p-3 shadow-sm">
              <div className="text-2xl font-bold text-foreground">{card.value}</div>
              <div className="text-xs text-muted-foreground">{card.label}</div>
            </div>
          ))}
          <div className="rounded-lg border bg-card p-3 shadow-sm">
            <div className="text-2xl font-bold text-primary">
              {PERIODS.find((x) => x.value === period)?.label ?? "всё время"}
            </div>
            <div className="text-xs text-muted-foreground">Период отображения</div>
          </div>
        </div>
      )}

      <h1 className="text-xl font-semibold">Лиды (CRM)</h1>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-primary">{message}</div>}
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
        <select
          className="rounded border px-2 py-1"
          value={assignedFilter ?? ""}
          onChange={(e) =>
            setAssignedFilter(e.target.value === "" ? null : Number(e.target.value))
          }
          title="Фильтр по ответственному"
        >
          <option value="">ответственный: все</option>
          {(leads ?? [])
            .filter((l) => l.assigned_user_id !== null)
            .reduce<{ id: number; name: string }[]>((acc, l) => {
              if (!acc.some((a) => a.id === l.assigned_user_id)) {
                acc.push({
                  id: l.assigned_user_id as number,
                  name: l.assigned_user_name ?? `Участник #${l.assigned_user_id}`,
                });
              }
              return acc;
            }, [])
            .map((a) => (
              <option key={a.id} value={a.id}>
                {a.name}
              </option>
            ))}
        </select>
        <select
          className="rounded border px-2 py-1"
          value={teamFilter}
          onChange={(e) => setTeamFilter(e.target.value)}
          title="Фильтр по команде ответственного"
        >
          <option value="">команда: все</option>
          {[...new Set((leads ?? []).flatMap((l) => l.assigned_user_teams ?? []))].map(
            (name) => (
              <option key={name} value={name}>
                {name}
              </option>
            ),
          )}
        </select>
        <span className="text-xs text-muted-foreground">Период:</span>
        {PERIODS.map((x) => (
          <button
            key={x.value}
            onClick={() => setPeriod(x.value)}
            className={
              period === x.value
                ? "rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground"
                : "rounded-full bg-primary/10 px-2 py-0.5 text-xs text-primary hover:bg-primary/20"
            }
            aria-pressed={period === x.value}
          >
            {x.label}
          </button>
        ))}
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

      {/* D-042 B6: bulk assignment bar for the central pool. */}
      {/* D-073: the same bar offers deletion of the selection. */}
      {(canAssign || canDelete) && selected.size > 0 && (
        <div className="flex flex-wrap items-center gap-2 rounded border border-primary/40 bg-primary/5 p-3 text-sm">
          <span className="font-medium">Выбрано лидов: {selected.size}</span>
          {canAssign && (
            <>
          <select
            className="rounded border px-2 py-1"
            value={bulkTarget}
            onChange={(e) => setBulkTarget(e.target.value)}
            title="Назначить выбранные central-лиды участнику"
          >
            <option value="">— участник —</option>
            {curators.length > 0
              ? curators.map((c) => (
                  <option key={c.id} value={String(c.id)} title={c.role}>
                    {c.label}
                  </option>
                ))
              : (leads ?? [])
                  .filter((l) => l.assigned_user_id !== null)
                  .reduce<{ id: number; name: string }[]>((acc, l) => {
                    if (!acc.some((x) => x.id === l.assigned_user_id)) {
                      acc.push({
                        id: l.assigned_user_id as number,
                        name: l.assigned_user_name ?? `Участник #${l.assigned_user_id}`,
                      });
                    }
                    return acc;
                  }, [])
                  .map((x) => (
                    <option key={x.id} value={x.id}>
                      {x.name}
                    </option>
                  ))}
          </select>
          <button
            className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
            disabled={bulkBusy || !bulkTarget}
            onClick={() => void bulkAssign()}
          >
            {bulkBusy ? "Назначаем…" : `Назначить выбранные (${selected.size})`}
          </button>
            </>
          )}
          <button
            className="rounded border px-2 py-1 hover:bg-accent"
            onClick={() => setSelected(new Set())}
          >
            Снять выделение
          </button>
          {canDelete && (
            <button
              className="rounded border border-red-200 bg-red-50 px-3 py-1 text-red-700 hover:bg-red-100 disabled:opacity-50 dark:border-red-500/30 dark:bg-red-500/15 dark:text-red-400 dark:hover:bg-red-500/25"
              title="Удалить выбранные лиды без возможности восстановления (D-073)"
              disabled={bulkBusy}
              onClick={() => void bulkDelete()}
            >
              Удалить ({selected.size})
            </button>
          )}
        </div>
      )}
      {leads && (
        <div className="overflow-x-auto">
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              {(canAssign || canDelete) && (
                <th className="w-8 py-2" title="Для массового назначения и удаления лидов" />
              )}
              <th className="py-2">ID</th>
              <th className="py-2">Тип</th>
              <th className="py-2">Пользователь</th>
              <th className="py-2" title="Что человек выбрал или подтвердил в боте, и его состояние">Намерения</th>
              <th className="py-2">Источник</th>
              <th className="py-2">Ответственный</th>
              {canReadFunnel && <th className="py-2">Стадия</th>}
              <th className="py-2">Создан</th>
              {(canAssign || canDelete) && <th className="py-2">Назначить куратора</th>}
            </tr>
          </thead>
          <tbody>
            {leads.map((l) => (
              <tr key={l.id} className="border-b">
                {(canAssign || canDelete) && (
                  <td className="py-2">
                    {(canDelete || (l.type === "central" && l.assigned_user_id === null)) && (
                      <input
                        type="checkbox"
                        aria-label={`Выбрать лид ${l.id}`}
                        checked={selected.has(l.id)}
                        onChange={() => toggleSelected(l.id)}
                      />
                    )}
                  </td>
                )}
                <td className="py-2">{l.id}</td>
                <td className="py-2">{l.type}</td>
                <td className="py-2">
                  {l.user_id ? (
                    <div className="flex flex-col">
                      <Link href={`/users/${l.user_id}`} className="underline">
                        {l.user_name ?? `Участник #${l.user_id}`}
                      </Link>
                      {[l.telegram_username ? `@${l.telegram_username}` : null, l.email, l.phone]
                        .filter(Boolean).length > 0 && (
                        <span className="text-xs text-muted-foreground">
                          {[l.telegram_username ? `@${l.telegram_username}` : null, l.email, l.phone]
                            .filter(Boolean).join(" · ")}
                        </span>
                      )}
                    </div>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="py-2">
                  <div className="flex flex-col gap-1">
                  {l.user_id ? (
                    <>
                      {(l.user_locale || l.user_country_name) && (
                        <span className="text-xs text-muted-foreground">
                          {[
                            l.user_locale ? `язык: ${l.user_locale.toUpperCase()}` : null,
                            l.user_country_name ? `страна: ${l.user_country_name}` : null,
                          ].filter(Boolean).join(" · ")}
                        </span>
                      )}
                      {l.consultation_open && (
                        <span className="w-fit rounded-full bg-amber-500/15 px-2 py-0.5 text-xs text-amber-700 dark:text-amber-400">
                          Запросил консультацию
                        </span>
                      )}
                      {l.channel_subscribed && (
                        <span className="w-fit rounded-full bg-green-500/15 px-2 py-0.5 text-xs text-green-700 dark:text-green-400">
                          Подписался на канал
                        </span>
                      )}
                      {(l.survey ?? []).length > 0 && (
                        <dl className="space-y-0.5 text-xs">
                          {(l.survey ?? []).map((item, index) => (
                            <div key={index} className="flex gap-1">
                              <dt className="shrink-0 text-muted-foreground">{item.question}:</dt>
                              <dd>{item.answer}</dd>
                            </div>
                          ))}
                        </dl>
                      )}
                    </>
                  ) : null}
                      {/* D-072: the current customer-funnel stage of the person
                          replaces the former "qualified" mark; an unset stage is
                          stated as such. */}
                      <span
                        className="w-fit text-xs font-medium text-primary"
                        title={
                          l.stage_code
                            ? "Текущая стадия клиентской воронки"
                            : "Стадия клиентской воронки не задана"
                        }
                      >
                        ● {l.stage_name_ru ?? l.stage_code ?? "стадия не задана (не определена)"}
                      </span>
                  </div>
                </td>
                <td className="py-2 text-xs">
                  {l.source ? (
                    <span
                      title="Источник — последнее касание персоны (D-015)"
                    >
                      {l.source}
                      {l.source_campaign && (
                        <span className="text-muted-foreground">
                          {" · "}
                          {l.source_campaign}
                        </span>
                      )}
                    </span>
                  ) : l.user_id ? (
                    <span className="text-muted-foreground">касаний нет</span>
                  ) : l.created_by ? (
                    <span className="text-muted-foreground">вручную</span>
                  ) : (
                    "—"
                  )}
                </td>
                <td className="py-2">
                  {l.assigned_user_id ? (
                    <div className="flex flex-col">
                      <Link href={`/users/${l.assigned_user_id}`} className="underline">
                        {l.assigned_user_name ?? `Участник #${l.assigned_user_id}`}
                      </Link>
                      <span className="text-xs text-muted-foreground">
                        {(l.assigned_user_teams ?? []).join(", ") || "вне команд"}
                      </span>
                    </div>
                  ) : l.type === "central" ? (
                    <span className="text-muted-foreground">пул</span>
                  ) : (
                    "—"
                  )}
                </td>
                {canReadFunnel && (
                  <td className="py-2">
                    {l.user_id ? (
                      stages.length > 0 && canWriteFunnel ? (
                        <select
                          className="rounded border px-1 py-0.5 text-xs"
                          value={l.stage_code ?? ""}
                          title="Текущая стадия воронки клиента (смена добавляет запись в историю)"
                          onChange={(e) => void changeStage(l, e.target.value)}
                        >
                          <option value="">— не задана —</option>
                          {stages.map((s) => (
                            <option key={s.code} value={s.code}>
                              {s.name_ru ?? s.code}
                            </option>
                          ))}
                        </select>
                      ) : (
                        <span className="text-xs">
                          {l.stage_name_ru ?? l.stage_code ?? "—"}
                        </span>
                      )
                    ) : (
                      <span className="text-muted-foreground">—</span>
                    )}
                  </td>
                )}
                <td className="py-2">{l.created_at.slice(0, 19).replace("T", " ")}</td>
                {(canAssign || canDelete) && (
                  <td className="py-2">
                    <div className="flex items-center gap-1 whitespace-nowrap">
                    {canAssign && l.type === "central" && (
                      <>
                        {curators.length > 0 ? (
                          <select
                            className="w-28 shrink rounded border px-1 py-0.5 text-xs"
                            value={assignTargets[l.id] ?? ""}
                            title="Куратор: владелец, руководитель команды или партнёр"
                            onChange={(e) =>
                              setAssignTargets((prev) => ({ ...prev, [l.id]: e.target.value }))
                            }
                          >
                            <option value="">— выберите куратора —</option>
                            {curators.map((c) => (
                              <option key={c.id} value={String(c.id)} title={c.role}>
                                {c.label}
                              </option>
                            ))}
                          </select>
                        ) : (
                          // No right to read the user list: the id is typed.
                          <input
                            className="w-24 rounded border px-1 py-0.5"
                            placeholder="ID пользователя"
                            value={assignTargets[l.id] ?? ""}
                            onChange={(e) =>
                              setAssignTargets((prev) => ({ ...prev, [l.id]: e.target.value }))
                            }
                          />
                        )}
                        <button
                          className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                          disabled={!assignTargets[l.id]}
                          onClick={() => void assign(l.id)}
                        >
                          Назначить
                        </button>
                      </>
                    )}
                    {canAssign && l.type === "personal" && (
                      <button
                        className="rounded border px-2 py-0.5 text-xs hover:bg-accent"
                        title="Вернуть лид в общий пул (D-042 B8)"
                        onClick={() => void returnToPool(l.id)}
                      >
                        В пул
                      </button>
                    )}
                    {canDelete && (
                      <button
                        className="rounded border border-red-200 bg-red-50 px-2 py-0.5 text-xs text-red-700 hover:bg-red-100 dark:border-red-500/30 dark:bg-red-500/15 dark:text-red-400 dark:hover:bg-red-500/25"
                        title="Удалить запись лида (D-071)"
                        onClick={() => void deleteLead(l)}
                      >
                        Удалить
                      </button>
                    )}
                    </div>
                  </td>
                )}
              </tr>
            ))}
          </tbody>
        </table>
        </div>
      )}
    </div>
  );
}
