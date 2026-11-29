/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import Link from "next/link";
import { useEffect, useState } from "react";

import { apiFetch, hasPermission, usePermission } from "@/lib/api";

interface UserRow {
  id: number;
  email: string | null;
  telegram_username: string | null;
  display_name: string | null;
  locale: string;
  country_code: string | null;
  status: string;
  created_at: string;
}

interface Role {
  code: string;
}

export default function UsersPage() {
  const [data, setData] = useState<{ total: number; items: UserRow[] } | null>(null);
  const [roles, setRoles] = useState<Role[]>([]);
  const [search, setSearch] = useState("");
  const [limit] = useState(50);
  const [offset, setOffset] = useState(0);
  const [error, setError] = useState<string | null>(null);

  async function load(offsetValue = offset, searchValue = search) {
    try {
      const params = new URLSearchParams({
        limit: String(limit),
        offset: String(offsetValue),
      });
      if (searchValue) params.set("search", searchValue);
      const list = await apiFetch<{ total: number; items: UserRow[] }>(
        `/api/v1/users?${params.toString()}`,
      );
      setData(list);
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  useEffect(() => {
    void load(0, "");
    if (hasPermission("roles:read")) {
      apiFetch<Role[]>("/api/v1/roles").then(setRoles).catch(() => setRoles([]));
    }
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, []);

  const canAssign = usePermission("roles:assign");

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Пользователи и роли</h1>
      <div className="flex gap-2">
        <input
          className="w-72 rounded border px-3 py-1 text-sm"
          placeholder="Поиск (email / имя)"
          value={search}
          onChange={(e) => setSearch(e.target.value)}
          onKeyDown={(e) => {
            if (e.key === "Enter") void load(0, search);
          }}
        />
        <button
          className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
          onClick={() => void load(0, search)}
        >
          Найти
        </button>
      </div>
      {error && <div className="text-destructive">{error}</div>}
      {data && (
        <>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">ID</th>
                <th className="py-2">Email</th>
                <th className="py-2">Имя</th>
                <th className="py-2">Язык</th>
                <th className="py-2">Страна</th>
                <th className="py-2">Статус</th>
              </tr>
            </thead>
            <tbody>
              {data.items.map((u) => (
                <tr key={u.id} className="border-b">
                  <td className="py-2">
                    <Link href={`/users/${u.id}`} className="underline">
                      {u.id}
                    </Link>
                  </td>
                  <td className="py-2">{u.telegram_username ? `@${u.telegram_username}` : (u.email ?? "—")}</td>
                  <td className="py-2">{u.display_name ?? "—"}</td>
                  <td className="py-2">{u.locale}</td>
                  <td className="py-2">{u.country_code ?? "—"}</td>
                  <td className="py-2">{u.status}</td>
                </tr>
              ))}
            </tbody>
          </table>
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
      {canAssign && roles.length > 0 && (
        <div className="text-xs text-muted-foreground">
          Назначение ролей — в карточке пользователя ({roles.length} ролей в справочнике).
        </div>
      )}
    </div>
  );
}
