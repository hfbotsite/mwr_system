/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import Link from "next/link";
import { useCallback, useEffect, useState, useSyncExternalStore } from "react";

import { apiFetch, hasPermission as hasPermissionStatic, usePermission } from "@/lib/api";
import { USER_STATUSES, USER_STATUS_RU, userStatusClass, userStatusLabel } from "@/lib/userStatus";

interface UserTeam {
  team_id: number;
  name: string;
  team_role: string;
}

interface UserRow {
  id: number;
  email: string | null;
  telegram_username: string | null;
  display_name: string | null;
  locale: string;
  country_code: string | null;
  status: string;
  created_at: string;
  roles: string[];
  teams?: UserTeam[];
  mwr_ref_url?: string | null;
}

interface Role {
  code: string;
  name_ru: string | null;
  name_en: string | null;
  is_system?: boolean;
  users_count?: number;
  permissions?: string[];
}

// System role display names (RBAC v7); custom groups use name_ru from the
// roles reference.
const ROLE_RU: Record<string, string> = {
  owner: "Владелец",
  team_manager: "Руководитель команды",
  partner: "Партнёр",
  sales_manager: "Менеджер по продажам",
  content_manager: "Контент-менеджер",
  analyst: "Аналитик",
  viewer: "Наблюдатель",
};

function roleLabel(code: string, rolesRef: Role[]) {
  const r = rolesRef.find((x) => x.code === code);
  return r?.name_ru ?? ROLE_RU[code] ?? code;
}

// Permissions that make a role nearly owner-level (DECISION_LOG тех.п.16/18):
// every permission picker warns before they are granted.
const PRIVILEGED_PERMS = ["users:write", "roles:assign"];

function privilegedWarning(perms: string[]): string | null {
  const granted = PRIVILEGED_PERMS.filter((p) => perms.includes(p));
  if (granted.length === 0) return null;
  return `Осторожно: ${granted.join(", ")} даёт роли возможности уровня владельца (создать пользователя-владельца, назначить роль owner). Выдавайте только тем, кому полностью доверяете.`;
}

export default function UsersPage() {
  const [data, setData] = useState<{ total: number; items: UserRow[] } | null>(null);
  const [roles, setRoles] = useState<Role[]>([]);
  const [search, setSearch] = useState("");
  // D-038: the Консультации dashboard tile deep-links here with
  // ?verification=awaiting_confirmation (registrations awaiting a human
  // confirmation in CRM).
  const [verificationFilter, setVerificationFilter] = useState("");
  const [limit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);

  const [allPerms, setAllPerms] = useState<string[]>([]);
  const [editingRole, setEditingRole] = useState<string | null>(null);
  const [draftPerms, setDraftPerms] = useState<string[]>([]);
  // Подтверждение удаления (Да/Нет) — для ролей и групп.
  const [confirm, setConfirm] = useState<{
    title: string;
    action: () => Promise<void>;
  } | null>(null);

  // «Добавить группу» form (owner only).
  const [showAddGroup, setShowAddGroup] = useState(false);
  const [showSysEditor, setShowSysEditor] = useState(false);
  const [sysCode, setSysCode] = useState("");
  const [sysName, setSysName] = useState("");
  const [sysPerms, setSysPerms] = useState<string[]>([]);
  const [groupCode, setGroupCode] = useState("");
  const [groupName, setGroupName] = useState("");
  const [groupPerms, setGroupPerms] = useState<string[]>([]);

  const canAssign = usePermission("roles:assign");
  // «Команда» column (D-039): assignment needs teams:manage; the team
  // names list needs teams:read (a subset of the users-page audience).
  const canManageTeams = usePermission("teams:manage");
  const [teams, setTeams] = useState<{ id: number; name: string }[]>([]);
  // Set (not a single id): overlapping ops on two rows must not clear
  // each other's busy flag — same pattern as statusBusy below.
  const [teamBusy, setTeamBusy] = useState<Set<number>>(new Set());
  // D-044: personal MWR Life referral URL — inline editor per row.
  const [mwrDraft, setMwrDraft] = useState<Record<number, string>>({});
  const [mwrBusy, setMwrBusy] = useState<Set<number>>(new Set());
  const canEditStatus = usePermission("users:write");
  const canWrite = usePermission("users:write");
  // Own account id: the status select is locked on the own row (lockout guard).
  const [ownId, setOwnId] = useState<number | null>(null);
  const [statusBusy, setStatusBusy] = useState<Set<number>>(() => new Set());

  // Per-browser preference store (SSR-safe read).
  const roleFilterStore = useSyncExternalStore(
    (cb) => {
      window.addEventListener("tgi_role_filter", cb);
      return () => window.removeEventListener("tgi_role_filter", cb);
    },
    () => localStorage.getItem("tgi_role_filter") ?? "all",
    () => "all",
  );
  const activeFilter = roleFilterStore;

  async function savePermissions(code: string) {
    try {
      // The editor changes rights only — the stored names go back unchanged
      // (sending the code as name_en used to erase the English name).
      const stored = roles.find((x) => x.code === code);
      await apiFetch(`/api/v1/roles/${code}`, {
        method: "PATCH",
        body: JSON.stringify({
          name_ru: stored?.name_ru ?? roleLabel(code, roles),
          name_en: stored?.name_en ?? code,
          permissions: draftPerms,
        }),
      });
      setMessage(`Права роли «${roleLabel(code, roles)}» обновлены`);
      setError(null);
      setEditingRole(null);
      await loadRoles();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  async function deleteRole(code: string) {
    try {
      await apiFetch(`/api/v1/roles/${code}`, { method: "DELETE" });
      setMessage(`Группа «${code}» удалена`);
      setError(null);
      await loadRoles();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  async function deleteGroup(code: string) {
    try {
      await apiFetch(`/api/v1/roles/${code}`, { method: "DELETE" });
      setMessage(`Группа «${code}» удалена`);
      setError(null);
      await loadRoles();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  function setRoleFilterPref(value: string) {
    localStorage.setItem("tgi_role_filter", value);
    window.dispatchEvent(new Event("tgi_role_filter"));
  }

  const load = useCallback(async (offsetValue = 0, searchValue = "") => {
    try {
      const params = new URLSearchParams({
        limit: String(limit),
        offset: String(offsetValue),
      });
      if (searchValue) params.set("search", searchValue);
      if (verificationFilter) params.set("verification_status", verificationFilter);
      const list = await apiFetch<{ total: number; items: UserRow[] }>(
        `/api/v1/users?${params.toString()}`,
      );
      setData(list);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }, [limit, verificationFilter]);

  // Deep link support: /users?verification=awaiting_confirmation (D-038).
  useEffect(() => {
    const v = new URLSearchParams(window.location.search).get("verification");
    if (v) setVerificationFilter(v);
  }, []);

  async function assignTeam(userId: number, teamId: string) {
    if (!teamId) return;
    setTeamBusy((prev) => new Set(prev).add(userId));
    try {
      await apiFetch(`/api/v1/teams/${teamId}/members`, {
        method: "POST",
        body: JSON.stringify({ user_id: userId, team_role: "partner" }),
      });
      setMessage(`Пользователь добавлен в команду (роль: partner)`);
      setError(null);
      await load(offset, search);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setTeamBusy((prev) => {
        const next = new Set(prev);
        next.delete(userId);
        return next;
      });
    }
  }

  async function removeTeam(userId: number, teamId: number, name: string) {
    if (!window.confirm(`Исключить пользователя из команды «${name}»?`)) return;
    setTeamBusy((prev) => new Set(prev).add(userId));
    try {
      await apiFetch(`/api/v1/teams/${teamId}/members/${userId}`, {
        method: "DELETE",
      });
      setMessage(`Пользователь исключён из команды «${name}»`);
      setError(null);
      await load(offset, search);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setTeamBusy((prev) => {
        const next = new Set(prev);
        next.delete(userId);
        return next;
      });
    }
  }

  async function saveMwrRef(userId: number) {
    const url = (mwrDraft[userId] ?? "").trim();
    setMwrBusy((prev) => new Set(prev).add(userId));
    try {
      await apiFetch(`/api/v1/users/${userId}/mwr-ref-url`, {
        method: "PATCH",
        body: JSON.stringify({ url: url || null }),
      });
      setMessage(url ? "Реф-ссылка MWR Life сохранена" : "Реф-ссылка очищена");
      setError(null);
      setMwrDraft((prev) => {
        const next = { ...prev };
        delete next[userId];
        return next;
      });
      await load(offset, search);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setMwrBusy((prev) => {
        const next = new Set(prev);
        next.delete(userId);
        return next;
      });
    }
  }

  const loadRoles = useCallback(async () => {
    if (!hasPermissionStatic("roles:read")) return;
    apiFetch<Role[]>("/api/v1/roles").then(setRoles).catch(() => setRoles([]));
    if (hasPermissionStatic("teams:read")) {
      apiFetch<{ id: number; name: string }[]>("/api/v1/teams")
        .then(setTeams)
        .catch(() => setTeams([]));
    }
    apiFetch<string[]>("/api/v1/permissions").then(setAllPerms).catch(() => setAllPerms([]));
  }, []);

  useEffect(() => {
    void load(0, "");
    void loadRoles();
  }, [load, loadRoles]);

  useEffect(() => {
    if (!canEditStatus) return;
    apiFetch<{ id: number }>("/api/v1/auth/me")
      .then((me) => setOwnId(me.id))
      .catch(() => setOwnId(null));
  }, [canEditStatus]);

  async function assignRole(userId: number, roleCode: string) {
    if (!roleCode) return;
    try {
      await apiFetch(`/api/v1/users/${userId}/roles`, {
        method: "POST",
        body: JSON.stringify({ role_code: roleCode }),
      });
      setMessage(`Роль «${roleLabel(roleCode, roles)}» назначена`);
      setError(null);
      await load(offset, search);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  function confirmRevokeRole(userId: number, roleCode: string, label: string) {
    setConfirm({
      title: `Снять роль «${label}» у этого пользователя?`,
      action: () => revokeRole(userId, roleCode),
    });
  }

  async function revokeRole(userId: number, roleCode: string) {
    try {
      await apiFetch(`/api/v1/users/${userId}/roles/${roleCode}`, {
        method: "DELETE",
      });
      setMessage(`Роль «${roleLabel(roleCode, roles)}» снята`);
      setError(null);
      await load(offset, search);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  // Статус аккаунта (D-030): выбор в выпадающем списке колонки «Статус»
  // применяется сразу, без подтверждения (запрос владельца).
  async function setUserStatus(userId: number, next: string) {
    if (!USER_STATUSES.includes(next)) return;
    // A set, not a single id: overlapping changes for different users must
    // not re-enable each other's select.
    setStatusBusy((prev) => new Set(prev).add(userId));
    try {
      await apiFetch(`/api/v1/users/${userId}/status`, {
        method: "PATCH",
        body: JSON.stringify({ status: next }),
      });
      // A user with several roles is rendered in several group tables —
      // update every row with this id.
      setData((prev) =>
        prev
          ? {
              ...prev,
              items: prev.items.map((u) => (u.id === userId ? { ...u, status: next } : u)),
            }
          : prev,
      );
      setMessage(`Статус изменён: ${USER_STATUS_RU[next]}`);
      setError(null);
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setStatusBusy((prev) => {
        const pending = new Set(prev);
        pending.delete(userId);
        return pending;
      });
    }
  }

  async function addGroup() {
    if (!/^[a-z][a-z0-9_-]{1,31}$/.test(groupCode)) {
      setError(
        "Код группы: только строчные латинские буквы, цифры, дефис и подчёркивание (начинается с буквы)",
      );
      return;
    }
    if (groupName.length < 1) {
      setError("Введите название группы");
      return;
    }
    try {
      await apiFetch("/api/v1/roles", {
        method: "POST",
        body: JSON.stringify({
          code: groupCode,
          name_ru: groupName,
          name_en: groupName,
          permissions: groupPerms,
        }),
      });
      setMessage(`Группа «${groupName}» добавлена`);
      setError(null);
      setGroupCode("");
      setGroupName("");
      setGroupPerms([]);
      setShowAddGroup(false);
      await loadRoles();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }

  // Group the loaded users by role. A user with several roles appears in
  // each of them; users without roles go to «Без роли».
  const groups: { label: string; code: string | null; users: UserRow[] }[] = [];
  if (data) {
    for (const r of roles) {
      const users = data.items.filter((u) => (u.roles ?? []).includes(r.code));
      if (users.length > 0 || activeFilter === r.code) {
        groups.push({
          label: roleLabel(r.code, roles),
          code: r.code,
          users,
        });
      }
    }
    const noRole = data.items.filter((u) => (u.roles ?? []).length === 0);
    if (noRole.length > 0) {
      groups.push({ label: "Без роли", code: null, users: noRole });
    }
  }
  const visibleGroups =
    activeFilter === "all"
      ? groups
      : groups.filter((g) => g.code === activeFilter || g.code === null);
  const shownGroups =
    activeFilter === "all" ? visibleGroups : visibleGroups.filter((g) => g.code === activeFilter || g.label === "Без роли");

  function userTable(users: UserRow[]) {
    return (
      // table-fixed + explicit column widths: identical geometry across
      // every group table (owner request — ровные колонки). «Статус»:
      // 153px of content (w-36 at the 17px root) + the 40px right gap the
      // owner asked for, so the select never touches «Роли».
      <table className="w-full table-fixed text-sm">
        <thead>
          <tr className="border-b text-left text-muted-foreground">
            <th className="w-12 py-2">ID</th>
            <th className="w-1/3 py-2">Пользователь</th>
            <th className="w-[193px] py-2 pr-[40px]">Статус</th>
            <th className="w-1/3 py-2">Роли</th>
            {canAssign && <th className="w-1/4 py-2">Назначить роль</th>}
            {canManageTeams && <th className="w-1/4 py-2">Команда</th>}
            {canWrite && <th className="w-1/4 py-2">Реф-ссылка MWR</th>}
          </tr>
        </thead>
        <tbody>
          {users.map((u) => (
            <tr key={u.id} className="border-b">
              <td className="py-2">
                <Link href={`/users/${u.id}`} className="underline">
                  {u.id}
                </Link>
              </td>
              <td className="py-2">
                <div className="font-medium">
                  {u.display_name ?? (u.telegram_username ? `@${u.telegram_username}` : (u.email ?? "—"))}
                </div>
                <div className="text-xs text-muted-foreground">
                  {u.telegram_username ? `@${u.telegram_username}` : (u.email ?? "")}
                </div>
              </td>
              <td className="py-2 pr-[40px]">
                {canEditStatus && USER_STATUSES.includes(u.status) ? (
                  <select
                    className={`w-full rounded border px-2 py-1 text-xs disabled:opacity-60 ${userStatusClass(u.status)}`}
                    value={u.status}
                    disabled={u.id === ownId || statusBusy.has(u.id)}
                    title={
                      u.id === ownId
                        ? "Свой аккаунт нельзя заблокировать или заархивировать"
                        : "Статус аккаунта — выбор применяется сразу"
                    }
                    onChange={(e) => void setUserStatus(u.id, e.target.value)}
                  >
                    {USER_STATUSES.map((s) => (
                      <option key={s} value={s}>
                        {USER_STATUS_RU[s]}
                      </option>
                    ))}
                  </select>
                ) : (
                  <span className={userStatusClass(u.status)}>{userStatusLabel(u.status)}</span>
                )}
              </td>
              <td className="py-2">
                <div className="flex flex-wrap gap-1">
                  {(u.roles ?? []).map((r) => (
                    <span key={r} className="rounded bg-secondary px-2 py-0.5 text-xs">
                      {roleLabel(r, roles)}
                      {canAssign && (
                        <button
                          className="ml-1 text-destructive"
                          title={`Снять роль «${roleLabel(r, roles)}»`}
                          onClick={() =>
                            confirmRevokeRole(u.id, r, roleLabel(r, roles))
                          }
                        >
                          ✕
                        </button>
                      )}
                    </span>
                  ))}
                </div>
              </td>
              {canAssign && (
                <td className="py-2">
                  <select
                    className="rounded border px-2 py-1 text-xs"
                    value=""
                    title="Назначить роль"
                    onChange={(e) => void assignRole(u.id, e.target.value)}
                  >
                    <option value="">— выберите —</option>
                    {roles
                      .filter((r) => !(u.roles ?? []).includes(r.code))
                      .map((r) => (
                        <option key={r.code} value={r.code}>
                          {roleLabel(r.code, roles)}
                        </option>
                      ))}
                  </select>
                </td>
              )}
              {canManageTeams && (
                <td className="py-2">
                  {u.roles.includes("owner") ? (
                    <span
                      className="text-xs text-muted-foreground"
                      title="Владелец не может быть членом команды (D-039)"
                    >
                      —
                    </span>
                  ) : (
                    <div className="flex flex-col gap-1">
                      {(u.teams ?? []).map((t) => (
                        <div key={t.team_id} className="flex items-center gap-1 text-xs">
                          <span className="font-medium">{t.name}</span>
                          <span className="text-muted-foreground">({t.team_role})</span>
                          <button
                            className="text-destructive"
                            title={`Исключить из команды «${t.name}»`}
                            disabled={teamBusy.has(u.id)}
                            onClick={() => void removeTeam(u.id, t.team_id, t.name)}
                          >
                            ✕
                          </button>
                        </div>
                      ))}
                      <select
                        className="rounded border px-2 py-1 text-xs"
                        value=""
                        title="Добавить в команду (роль в команде: partner)"
                        disabled={teamBusy.has(u.id)}
                        onChange={(e) => void assignTeam(u.id, e.target.value)}
                      >
                        <option value="">— команда —</option>
                        {teams
                          .filter((t) => !(u.teams ?? []).some((m) => m.team_id === t.id))
                          .map((t) => (
                            <option key={t.id} value={t.id}>
                              {t.name}
                            </option>
                          ))}
                      </select>
                    </div>
                  )}
                </td>
              )}
              {canWrite && (
                <td className="py-2">
                  <div className="flex items-center gap-1">
                    <input
                      className="w-44 rounded border px-1 py-0.5 text-xs"
                      placeholder="https://mwrlifekz.com/..."
                      value={mwrDraft[u.id] ?? u.mwr_ref_url ?? ""}
                      onChange={(e) =>
                        setMwrDraft((prev) => ({ ...prev, [u.id]: e.target.value }))
                      }
                      onKeyDown={(e) => {
                        if (e.key === "Enter") void saveMwrRef(u.id);
                      }}
                      title="Персональная реф-ссылка MWR Life (D-044): делает «MWR Life» в приписке кликабельным и расширяет тег [[MWR]]"
                      disabled={mwrBusy.has(u.id)}
                    />
                    <button
                      className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                      disabled={mwrBusy.has(u.id)}
                      title="Сохранить реф-ссылку"
                      onClick={() => void saveMwrRef(u.id)}
                    >
                      ✓
                    </button>
                  </div>
                </td>
              )}
            </tr>
          ))}
        </tbody>
      </table>
    );
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Пользователи и группы</h1>
      <div className="flex flex-wrap gap-2">
        <input
          className="w-72 rounded border px-3 py-1 text-sm"
          placeholder="Поиск (email / имя)"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void load(0, search);
          }}
        />
        <select
          className="rounded border px-2 py-1 text-sm"
          value={verificationFilter}
          onChange={(e) => setVerificationFilter(e.target.value)}
          title="Фильтр по последнему статусу верификации регистрации (D-038)"
        >
          <option value="">верификация: все</option>
          <option value="awaiting_confirmation">ожидают подтверждения</option>
          <option value="registration_confirmed">регистрация подтверждена</option>
          <option value="active_membership_confirmed">членство подтверждено</option>
          <option value="not_started">не начата</option>
          <option value="link_sent">ссылка отправлена</option>
          <option value="rejected">отклонена</option>
          <option value="needs_review">требует проверки</option>
        </select>
        <button
          className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
          onClick={() => void load(0, search)}
        >
          Найти
        </button>
      </div>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}
      {data && (
        <>
          {/* Фильтр по группам */}
          <div className="flex flex-wrap items-center gap-2">
            <button
              className={`rounded-full px-3 py-1 text-sm ${
                activeFilter === "all"
                  ? "bg-primary text-primary-foreground"
                  : "border hover:bg-accent"
              }`}
              onClick={() => setRoleFilterPref("all")}
            >
              Все ({data.total})
            </button>
            {roles.map((r) => {
              const n = data.items.filter((u) => (u.roles ?? []).includes(r.code)).length;
              return (
                <button
                  key={r.code}
                  className={`rounded-full px-3 py-1 text-sm ${
                    activeFilter === r.code
                      ? "bg-primary text-primary-foreground"
                      : "border hover:bg-accent"
                  }`}
                  onClick={() => setRoleFilterPref(r.code)}
                >
                  {roleLabel(r.code, roles)} ({n})
                </button>
              );
            })}
          </div>

          {shownGroups.map((g) => (
            <section
              key={g.code ?? "none"}
              className="rounded-lg border bg-card p-4 shadow-sm"
            >
              <h2 className="mb-2 font-semibold">
                {g.label}{" "}
                <span className="text-sm font-normal text-muted-foreground">
                  ({g.users.length})
                </span>
              </h2>
              {userTable(g.users)}
            </section>
          ))}

          <div className="flex items-center gap-3 text-sm">
            <span>Всего: {data.total}</span>
            <button
              className="rounded border px-2 py-1 disabled:opacity-40"
              disabled={offset === 0}
              onClick={() => {
                const prev = Math.max(0, offset - limit);
                setOffset(prev);
                void load(prev);
              }}
            >
              ← Назад
            </button>
            <button
              className="rounded border px-2 py-1 disabled:opacity-40"
              disabled={offset + limit >= data.total}
              onClick={() => {
                const next = offset + limit;
                setOffset(next);
                void load(next);
              }}
            >
              Вперёд →
            </button>
          </div>
        </>
      )}

      {canAssign && (
        <section className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">
            Управление системными ролями
            <span
              className="ml-2 cursor-help text-xs font-normal text-muted-foreground"
              title="Системные роли — часть RBAC-матрицы. Изменение прав влияет на доступ всех пользователей с этой ролью. Удаление доступно, только если роль никому не назначена. Роль владельца защищена — её права менять и удалять её нельзя. Осторожно: при миграции, пересчитывающей матрицу, seed-сверка восстанавливает удалённую системную роль и возвращает системным ролям права из матрицы кода."
            >
              ⓘ
            </span>
          </h2>
          {showSysEditor && (
            <div className="mb-3 space-y-2 rounded border p-3">
              <input
                className="w-64 rounded border px-2 py-1 text-sm"
                placeholder="Код системной роли (латиница)"
                value={sysCode}
                onChange={(e) => setSysCode(e.target.value)}
              />
              <input
                className="w-64 rounded border px-2 py-1 text-sm"
                placeholder="Название (напр. Старший партнёр)"
                value={sysName}
                onChange={(e) => setSysName(e.target.value)}
              />
              <div className="flex flex-wrap gap-3 text-sm">
                {allPerms.map((pc) => (
                  <label key={pc} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={sysPerms.includes(pc)}
                      onChange={(e) =>
                        setSysPerms((d) =>
                          e.target.checked ? [...d, pc] : d.filter((x) => x !== pc),
                        )
                      }
                    />
                    {pc}
                  </label>
                ))}
              </div>
              {privilegedWarning(sysPerms) && (
                <div className="text-xs text-destructive">
                  {privilegedWarning(sysPerms)}
                </div>
              )}
              <div className="flex gap-2">
                <button
                  className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                  disabled={sysCode.length < 2 || sysPerms.length === 0}
                  onClick={() =>
                    void (async () => {
                      try {
                        await apiFetch("/api/v1/roles", {
                          method: "POST",
                          body: JSON.stringify({
                            code: sysCode,
                            name_ru: sysName || sysCode,
                            name_en: sysCode,
                            permissions: sysPerms,
                            is_system: true,
                          }),
                        });
                        setMessage(`Системная роль «${sysCode}» добавлена`);
                        setError(null);
                        setSysCode("");
                        setSysName("");
                        setSysPerms([]);
                        setShowSysEditor(false);
                        await loadRoles();
                      } catch (e) {
                        setMessage(null);
                        setError(e instanceof Error ? e.message : "ошибка");
                      }
                    })()
                  }
                >
                  Создать
                </button>
                <button
                  className="rounded-full border px-3 py-1 text-sm hover:bg-accent"
                  onClick={() => setShowSysEditor(false)}
                >
                  Отмена
                </button>
              </div>
            </div>
          )}
          {!showSysEditor && (
            <button
              className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
              onClick={() => setShowSysEditor(true)}
            >
              Добавить системную роль
            </button>
          )}
          <h2 className="mb-2 font-semibold pt-2">
            Группы (роли)
            <span
              className="ml-2 cursor-help text-xs text-muted-foreground"
              title="Группы — это роли пользователей. Права роли меняет владелец — «Изменить права» рядом с ролью; новые группы можно создавать сразу с правами. Роль владельца защищена. При миграции, пересчитывающей матрицу, сид-сверка снимает права с ролей, которых нет в матрице кода."
            >
              ⓘ
            </span>
          </h2>
          <ul className="mb-3 text-sm">
            {roles.map((r) => (
              <li key={r.code} className="flex items-center gap-2">
                <span className="font-medium">{roleLabel(r.code, roles)}</span>
                <span className="text-muted-foreground"> — {r.code}</span>
                {r.code === "owner" ? (
                  <span
                    className="text-xs text-muted-foreground"
                    title="Роль владельца защищена: её нельзя удалить и с неё нельзя снять права — она обеспечивает доступ к системе"
                  >
                    🔒 обязательная
                  </span>
                ) : (
                  <>
                    <button
                      className="text-xs text-primary underline"
                      title="Изменить права роли (владелец)"
                      onClick={() => {
                        setDraftPerms(r.permissions ?? []);
                        setEditingRole(r.code);
                      }}
                    >
                      Изменить права
                    </button>
                    <button
                      className="text-[18px] leading-none text-red-600 hover:text-red-800"
                      title={
                        r.is_system
                          ? "Удалить системную роль (владелец). Осторожно: seed-сверка может восстановить роль при следующей миграции; удаление доступно только если роль никому не назначена"
                          : "Удалить группу (доступно, если она не назначена пользователям)"
                      }
                      onClick={() =>
                        setConfirm(
                          r.is_system
                            ? {
                                title: `Удалить системную роль «${roleLabel(r.code, roles)}»?`,
                                action: () => deleteRole(r.code),
                              }
                            : {
                                title: `Удалить группу «${roleLabel(r.code, roles)}»?`,
                                action: () => deleteGroup(r.code),
                              },
                        )
                      }
                    >
                      ✕
                    </button>
                  </>
                )}
              </li>
            ))}
          </ul>
          {editingRole && (
            <div className="mb-3 space-y-2 rounded border p-3">
              <div className="text-sm font-medium">
                Права роли «{roleLabel(editingRole, roles)}»
              </div>
              <div className="flex flex-wrap gap-3 text-sm">
                {allPerms.map((pc) => (
                  <label key={pc} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={draftPerms.includes(pc)}
                      onChange={(e) =>
                        setDraftPerms((d) =>
                          e.target.checked ? [...d, pc] : d.filter((x) => x !== pc),
                        )
                      }
                    />
                    {pc}
                  </label>
                ))}
              </div>
              {privilegedWarning(draftPerms) && (
                <div className="text-xs text-destructive">
                  {privilegedWarning(draftPerms)}
                </div>
              )}
              <div className="flex gap-2">
                <button
                  className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
                  onClick={() => void savePermissions(editingRole)}
                >
                  Сохранить права
                </button>
                <button
                  className="rounded-full border px-3 py-1 text-sm hover:bg-accent"
                  onClick={() => setEditingRole(null)}
                >
                  Отмена
                </button>
              </div>
            </div>
          )}
          {!showAddGroup ? (
            <button
              className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
              onClick={() => setShowAddGroup(true)}
            >
              Добавить группу
            </button>
          ) : (
            <div className="space-y-2 rounded border p-3">
              <input
                className="w-64 rounded border px-2 py-1 text-sm"
                placeholder="Код группы (латиница, напр. regional-manager)"
                value={groupCode}
                onChange={(e) => setGroupCode(e.target.value)}
              />
              <input
                className="w-64 rounded border px-2 py-1 text-sm"
                placeholder="Название (напр. Региональный менеджер)"
                value={groupName}
                onChange={(e) => setGroupName(e.target.value)}
              />
              <div className="flex flex-wrap gap-3 text-sm">
                {allPerms.map((pc) => (
                  <label key={pc} className="flex items-center gap-1">
                    <input
                      type="checkbox"
                      checked={groupPerms.includes(pc)}
                      onChange={(e) =>
                        setGroupPerms((d) =>
                          e.target.checked ? [...d, pc] : d.filter((x) => x !== pc),
                        )
                      }
                    />
                    {pc}
                  </label>
                ))}
              </div>
              {privilegedWarning(groupPerms) && (
                <div className="text-xs text-destructive">
                  {privilegedWarning(groupPerms)}
                </div>
              )}
              <div className="flex gap-2">
                <button
                  className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                  disabled={groupCode.length < 2 || groupName.length < 1}
                  onClick={() => void addGroup()}
                >
                  Создать группу
                </button>
                <button
                  className="rounded-full border px-3 py-1 text-sm hover:bg-accent"
                  onClick={() => setShowAddGroup(false)}
                >
                  Отмена
                </button>
              </div>
              <p className="text-xs text-muted-foreground">
                Группу можно создать сразу с правами; позже права меняются
                кнопкой «Изменить права». При миграции, пересчитывающей
                матрицу, сид-сверка снимает права с ролей, которых нет в
                матрице кода.
              </p>
            </div>
          )}
        </section>
      )}
      {confirm && (
        <div
          className="fixed inset-0 z-50 flex items-center justify-center bg-black/50 p-4"
          onClick={() => setConfirm(null)}
        >
          <div
            className="w-full max-w-sm rounded-lg bg-card p-4 shadow-xl"
            onClick={(e) => e.stopPropagation()}
            data-testid="delete-confirm"
          >
            <div className="text-sm font-medium">{confirm.title}</div>
            <div className="mt-3 flex justify-end gap-2">
              <button
                className="rounded-full border px-3 py-1 text-sm hover:bg-accent"
                onClick={() => setConfirm(null)}
              >
                Нет
              </button>
              <button
                className="rounded-full bg-destructive px-3 py-1 text-sm text-white hover:opacity-90"
                onClick={() => {
                  const action = confirm.action;
                  setConfirm(null);
                  void action();
                }}
              >
                Да
              </button>
            </div>
          </div>
        </div>
      )}

    </div>
  );
}
