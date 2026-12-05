/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import Link from "next/link";
import { Fragment, useCallback, useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

// D-040 (owner request 05.12.2026): the Teams page is a working panel —
// per-team leader/members with personal leads, delivered posts (30 days)
// and overdue tasks. Membership is managed on «Пользователи и группы»
// (D-039), so there is no add-member UI here.
interface MemberOverview {
  user_id: number;
  name: string | null;
  team_role: string;
  personal_leads: number;
  posts_published: number;
  overdue_tasks: number;
  earliest_overdue_date: string | null;
}
interface TeamOverview {
  team_id: number;
  name: string;
  // The leader is the member holding the PLATFORM role team_manager
  // (assigned via «Назначить роль» on the Users page) — not the technical
  // creator field.
  leader_user_id: number | null;
  leader_name: string | null;
  members: MemberOverview[];
}

const sum = (rows: MemberOverview[], key: "personal_leads" | "posts_published" | "overdue_tasks") =>
  rows.reduce((acc, m) => acc + m[key], 0);

export default function TeamsPage() {
  const [teams, setTeams] = useState<TeamOverview[] | null>(null);
  const [name, setName] = useState("");
  const [expanded, setExpanded] = useState<number | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canManage = usePermission("teams:manage");

  const load = useCallback(async () => {
    try {
      setTeams(await apiFetch<TeamOverview[]>("/api/v1/teams/overview"));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function createTeam() {
    try {
      await apiFetch("/api/v1/teams", { method: "POST", body: JSON.stringify({ name }) });
      setName("");
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Команды</h1>
      {error && <div className="text-destructive">{error}</div>}
      {canManage && (
        <div className="flex items-center gap-2 rounded border p-3 text-sm">
          <input
            className="w-64 rounded border px-2 py-1"
            placeholder="Название команды"
            value={name}
            onChange={(e) => setName(e.target.value)}
          />
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void createTeam()}>
            Создать команду
          </button>
          <span className="text-xs text-muted-foreground">
            Состав команды задаётся на странице{" "}
            <Link href="/users" className="text-primary hover:underline">
              Пользователи и группы
            </Link>{" "}
            (колонка «Команда»)
          </span>
        </div>
      )}
      {teams && teams.length === 0 && (
        <div className="text-sm text-muted-foreground">Команд пока нет</div>
      )}
      {teams && teams.length > 0 && (
        <table className="w-full table-fixed text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="w-[28%] py-2">Команда</th>
              <th className="w-[16%] py-2">Руководитель</th>
              <th className="w-[10%] py-2 text-right">Участников</th>
              <th className="w-[14%] py-2 text-right">Персональные лиды</th>
              <th className="w-[14%] py-2 text-right">Публикаций (30 дн.)</th>
              <th className="w-[12%] py-2 text-right">Просрочено</th>
              <th className="w-[6%]" />
            </tr>
          </thead>
          <tbody>
            {teams.map((t) => {
              const open = expanded === t.team_id;
              const overdue = sum(t.members, "overdue_tasks");
              return (
                <Fragment key={t.team_id}>
                  <tr
                    className="cursor-pointer border-b transition-colors hover:bg-accent/40"
                    onClick={() => setExpanded(open ? null : t.team_id)}
                    title={open ? "Свернуть состав" : "Показать состав команды"}
                  >
                    <td className="py-2 font-medium">{t.name}</td>
                    <td className="py-2">
                      {t.leader_name ?? (
                        <span
                          className="text-xs text-muted-foreground"
                          title="Руководитель не назначен — назначьте участнику роль team_manager на странице «Пользователи и группы»"
                        >
                          не назначен
                        </span>
                      )}
                    </td>
                    <td className="py-2 text-right">{t.members.length}</td>
                    <td className="py-2 text-right">{sum(t.members, "personal_leads")}</td>
                    <td className="py-2 text-right">{sum(t.members, "posts_published")}</td>
                    <td
                      className={`py-2 text-right ${
                        overdue > 0 ? "font-semibold text-destructive" : ""
                      }`}
                    >
                      {overdue}
                    </td>
                    <td className="py-2 text-right text-muted-foreground">
                      {open ? "▾" : "▸"}
                    </td>
                  </tr>
                  {open && (
                    <tr className="border-b bg-muted/30">
                      <td colSpan={7} className="p-3">
                        {t.members.length === 0 ? (
                          <div className="text-xs text-muted-foreground">
                            Участников нет — назначьте их на странице «Пользователи и
                            группы» (колонка «Команда»)
                          </div>
                        ) : (
                          <table className="w-full text-sm">
                            <thead>
                              <tr className="border-b text-left text-muted-foreground">
                                <th className="py-1.5">Участник</th>
                                <th className="py-1.5">Роль в команде</th>
                                <th className="py-1.5 text-right">Персональные лиды</th>
                                <th className="py-1.5 text-right">Публикаций (30 дн.)</th>
                                <th className="py-1.5 text-right">Просрочено</th>
                              </tr>
                            </thead>
                            <tbody>
                              {t.members.map((m) => (
                                <tr key={m.user_id} className="border-b last:border-b-0">
                                  <td className="py-1.5">
                                    <Link
                                      href={`/users/${m.user_id}`}
                                      className="font-medium underline underline-offset-2"
                                    >
                                      {m.name ?? `user ${m.user_id}`}
                                    </Link>
                                  </td>
                                  <td className="py-1.5">
                                    {t.leader_user_id === m.user_id ? (
                                      <span
                                        className="font-medium text-primary"
                                        title="Руководитель команды (платформенная роль team_manager)"
                                      >
                                        ● руководитель
                                      </span>
                                    ) : (
                                      <span className="text-muted-foreground">
                                        {m.team_role}
                                      </span>
                                    )}
                                  </td>
                                  <td className="py-1.5 text-right">
                                    <Link
                                      href={`/leads?assigned=${m.user_id}&type=personal`}
                                      className="hover:underline"
                                      title="Персональные лиды участника в CRM"
                                    >
                                      {m.personal_leads}
                                    </Link>
                                  </td>
                                  <td className="py-1.5 text-right">
                                    <Link
                                      href="/studio"
                                      className="hover:underline"
                                      title="Доставленные публикации с материалами участника за 30 дней"
                                    >
                                      {m.posts_published}
                                    </Link>
                                  </td>
                                  <td className="py-1.5 text-right">
                                    {m.overdue_tasks > 0 ? (
                                      <Link
                                        href={
                                          m.earliest_overdue_date
                                            ? `/scheduler?date=${m.earliest_overdue_date}`
                                            : "/scheduler"
                                        }
                                        className="font-semibold text-destructive hover:underline"
                                        title={`Открыть в органайзере дату самой ранней просроченной задачи${
                                          m.earliest_overdue_date
                                            ? ` (${m.earliest_overdue_date})`
                                            : ""
                                        }`}
                                      >
                                        {m.overdue_tasks} →
                                      </Link>
                                    ) : (
                                      <span className="text-muted-foreground">0</span>
                                    )}
                                  </td>
                                </tr>
                              ))}
                            </tbody>
                          </table>
                        )}
                      </td>
                    </tr>
                  )}
                </Fragment>
              );
            })}
          </tbody>
        </table>
      )}
      {teams && teams.length > 0 && (
        <div className="text-xs text-muted-foreground">
          Публикации — доставленные посты с материалами участника за последние 30 дней.
          Персональные лиды — за всё время. Просрочено — невыполненные задачи с датой
          ранее сегодня; клик открывает органайзер на дате самой ранней задачи.
        </div>
      )}
    </div>
  );
}
