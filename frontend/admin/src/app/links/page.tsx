/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch, usePermission } from "@/lib/api";

interface ShareLink {
  id: number;
  code: string;
  url: string;
  source: string;
  campaign: string | null;
  referrer_type: string;
  referrer_user_id: number | null;
  is_active: boolean;
}

const SOURCES = ["instagram", "facebook", "tiktok", "youtube", "telegram", "seo", "forum", "other"];

export default function LinksPage() {
  const [links, setLinks] = useState<ShareLink[] | null>(null);
  const [source, setSource] = useState("instagram");
  const [referrerType, setReferrerType] = useState<"system" | "partner" | "user">("system");
  const [referrerId, setReferrerId] = useState("");
  const [campaign, setCampaign] = useState("");
  const [error, setError] = useState<string | null>(null);
  const [createdUrl, setCreatedUrl] = useState<string | null>(null);
  const canManage = usePermission("links:manage");

  const load = useCallback(async () => {
    try {
      setLinks(await apiFetch<ShareLink[]>("/api/v1/links"));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function create() {
    try {
      const payload: Record<string, string | number> = { source, referrer_type: referrerType };
      if (campaign) payload.campaign = campaign;
      if (referrerType !== "system") payload.referrer_user_id = Number(referrerId);
      const created = await apiFetch<{ url: string }>("/api/v1/links", {
        method: "POST",
        body: JSON.stringify(payload),
      });
      setCreatedUrl(created.url);
      setCampaign("");
      setReferrerId("");
      await load();
    } catch (e) {
      setCreatedUrl(null);
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  async function deactivate(id: number) {
    try {
      await apiFetch(`/api/v1/links/${id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_active: false }),
      });
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Источники трафика — Share Links (D-015)</h1>
      {error && <div className="text-destructive">{error}</div>}
      {createdUrl && (
        <div className="rounded border p-2 text-sm">
          Создана ссылка: <code>{createdUrl}</code>
        </div>
      )}
      {canManage && (
        <div className="flex flex-wrap items-center gap-2 rounded border p-3 text-sm">
          <select className="rounded border px-2 py-1" value={source} onChange={(e) => setSource(e.target.value)}>
            {SOURCES.map((s) => (
              <option key={s}>{s}</option>
            ))}
          </select>
          <input className="w-40 rounded border px-2 py-1" placeholder="Кампания" value={campaign} onChange={(e) => setCampaign(e.target.value)} />
          <select className="rounded border px-2 py-1" value={referrerType} onChange={(e) => setReferrerType(e.target.value as "system" | "partner" | "user")}>
            <option value="system">system</option>
            <option value="partner">partner</option>
            <option value="user">user</option>
          </select>
          {referrerType !== "system" && (
            <input className="w-28 rounded border px-2 py-1" placeholder="ID пользователя" value={referrerId} onChange={(e) => setReferrerId(e.target.value)} />
          )}
          <button className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90" onClick={() => void create()}>
            Создать ссылку
          </button>
        </div>
      )}
      {links && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Код</th>
              <th className="py-2">Источник</th>
              <th className="py-2">Кампания</th>
              <th className="py-2">Реферер</th>
              <th className="py-2">Активна</th>
              {canManage && <th className="py-2">Действия</th>}
            </tr>
          </thead>
          <tbody>
            {links.map((l) => (
              <tr key={l.id} className="border-b">
                <td className="py-2">{l.id}</td>
                <td className="py-2 font-mono">{l.code}</td>
                <td className="py-2">{l.source}</td>
                <td className="py-2">{l.campaign ?? "—"}</td>
                <td className="py-2">
                  {l.referrer_type}
                  {l.referrer_user_id ? ` #${l.referrer_user_id}` : ""}
                </td>
                <td className="py-2">{l.is_active ? "да" : "нет"}</td>
                {canManage && (
                  <td className="py-2">
                    {l.is_active && (
                      <button className="rounded-full bg-primary px-2 py-0.5 text-xs text-primary-foreground hover:bg-primary/90" onClick={() => void deactivate(l.id)}>
                        Деактивировать
                      </button>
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
