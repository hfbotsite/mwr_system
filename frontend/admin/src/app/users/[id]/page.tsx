/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import { useParams } from "next/navigation";
import { useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";
import { userStatusLabel } from "@/lib/userStatus";

interface Full {
  profile: {
    id: number;
    email: string | null;
    display_name: string | null;
    locale: string;
    country_code: string | null;
    status: string;
    telegram_accounts: {
      telegram_user_id: number;
      username: string | null;
      is_primary: boolean;
    }[];
  };
  roles: string[];
  intents: { code: string; name_ru: string; source: string; confidence: number | null }[];
  registration: {
    current_status: string;
    dates: Record<string, string | null>;
    loss_reasons: string[];
  };
  consents: { consent_type_code: string; granted: boolean }[];
}

const ROLE_CODES = [
  "owner", "team_manager", "partner", "sales_manager",
  "content_manager", "analyst", "viewer",
];

export default function UserDetailPage() {
  const params = useParams<{ id: string }>();
  const [data, setData] = useState<Full | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [roleCode, setRoleCode] = useState("partner");
  const canAssign = usePermission("roles:assign");

  async function load() {
    try {
      setData(await apiFetch<Full>(`/api/v1/users/${params.id}/full`));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  useEffect(() => {
    void load();
    // eslint-disable-next-line react-hooks/exhaustive-deps
  }, [params.id]);

  async function assignRole(code: string) {
    try {
      await apiFetch(`/api/v1/users/${params.id}/roles`, {
        method: "POST",
        body: JSON.stringify({ role_code: code }),
      });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  async function revokeRole(code: string) {
    try {
      await apiFetch(`/api/v1/users/${params.id}/roles/${code}`, { method: "DELETE" });
      await load();
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }

  if (error) return <div className="text-destructive">{error}</div>;
  if (!data) return <div>Загрузка…</div>;

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">
        Пользователь #{data.profile.id}: {data.profile.display_name ?? data.profile.email ?? "—"}
      </h1>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Профиль</h2>
        <div className="grid grid-cols-2 gap-x-8 gap-y-1 text-sm">
          <div>Email: {data.profile.email ?? "—"}</div>
          <div>Locale: {data.profile.locale}</div>
          <div>Страна: {data.profile.country_code ?? "—"}</div>
          <div>Статус: {userStatusLabel(data.profile.status)}</div>
          <div className="col-span-2">
            Telegram:{" "}
            {data.profile.telegram_accounts
              .map((t) => `${t.telegram_user_id}${t.username ? ` (@${t.username})` : ""}`)
              .join(", ") || "—"}
          </div>
        </div>
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Роли</h2>
        <div className="mb-2 flex flex-wrap gap-2">
          {data.roles.map((r) => (
            <span key={r} className="rounded bg-secondary px-2 py-1 text-sm">
              {r}
              {canAssign && (
                <button
                  className="ml-2 text-destructive"
                  onClick={() => void revokeRole(r)}
                  title="Снять роль"
                >
                  ✕
                </button>
              )}
            </span>
          ))}
        </div>
        {canAssign && (
          <div className="flex items-center gap-2">
            <select
              className="rounded border px-2 py-1 text-sm"
              value={roleCode}
              onChange={(e) => setRoleCode(e.target.value)}
            >
              {ROLE_CODES.filter((c) => !data.roles.includes(c)).map((c) => (
                <option key={c}>{c}</option>
              ))}
            </select>
            <button
              className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
              onClick={() => void assignRole(roleCode)}
            >
              Назначить
            </button>
          </div>
        )}
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Намерения</h2>
        {data.intents.length === 0 ? (
          <div className="text-sm text-muted-foreground">—</div>
        ) : (
          <ul className="text-sm">
            {data.intents.map((i) => (
              <li key={i.code}>
                {i.name_ru} <span className="text-muted-foreground">({i.source})</span>
              </li>
            ))}
          </ul>
        )}
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Регистрация</h2>
        <div className="text-sm">
          Статус: <strong>{data.registration.current_status}</strong>
        </div>
        <ul className="mt-1 text-sm text-muted-foreground">
          {Object.entries(data.registration.dates).map(([k, v]) => (
            <li key={k}>
              {k}: {v ?? "—"}
            </li>
          ))}
          {data.registration.loss_reasons.map((r, idx) => (
            <li key={idx} className="text-destructive">
              Причина потери: {r}
            </li>
          ))}
        </ul>
      </section>

      <section className="rounded-lg border p-4">
        <h2 className="mb-2 font-medium">Согласия</h2>
        <ul className="text-sm">
          {data.consents.map((c) => (
            <li key={c.consent_type_code}>
              {c.consent_type_code}:{" "}
              <strong className={c.granted ? "" : "text-destructive"}>
                {c.granted ? "выдано" : "нет/отозвано"}
              </strong>
            </li>
          ))}
        </ul>
      </section>
    </div>
  );
}
