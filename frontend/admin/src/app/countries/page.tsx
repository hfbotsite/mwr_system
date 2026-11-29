/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import { useCallback, useEffect, useState } from "react";

import { ApiError, apiFetch, usePermission } from "@/lib/api";

interface Country {
  id: number;
  code: string;
  name_en: string;
  name_ru: string;
  promotion_status: string;
}

const STATUSES = ["research", "approved_for_promotion", "test_market", "restricted", "disabled"];

const STATUS_RU: Record<string, string> = {
  research: "исследование",
  approved_for_promotion: "одобрено для продвижения",
  test_market: "тестовый рынок",
  restricted: "ограничено",
  disabled: "отключено",
};

export default function CountriesPage() {
  const [rows, setRows] = useState<Country[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const canManage = usePermission("countries:manage");

  const load = useCallback(async () => {
    try {
      setRows(await apiFetch<Country[]>("/api/v1/countries"));
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "error");
    }
  }, []);

  useEffect(() => {
    void load();
  }, [load]);

  async function setStatus(country: Country, promotion_status: string) {
    try {
      await apiFetch(`/api/v1/countries/${country.id}`, {
        method: "PATCH",
        body: JSON.stringify({ promotion_status }),
      });
      await load();
    } catch (e) {
      setError(e instanceof ApiError ? e.message : "error");
    }
  }

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Страны (справочник D-004)</h1>
      {error && <div className="text-destructive">{error}</div>}
      {rows && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">Код</th>
              <th className="py-2">Название</th>
              <th className="py-2">Статус продвижения</th>
              {canManage && <th className="py-2">Изменить</th>}
            </tr>
          </thead>
          <tbody>
            {rows.map((c) => (
              <tr key={c.id} className="border-b">
                <td className="py-2 font-medium">{c.code}</td>
                <td className="py-2">{c.name_ru} / {c.name_en}</td>
                <td className="py-2">{STATUS_RU[c.promotion_status] ?? c.promotion_status}</td>
                {canManage && (
                  <td className="py-2">
                    <select
                      className="rounded border px-1 py-0.5 text-xs"
                      value={c.promotion_status}
                      onChange={(e) => void setStatus(c, e.target.value)}
                    >
                      {STATUSES.map((s) => (
                        <option key={s} value={s}>
                          {STATUS_RU[s] ?? s}
                        </option>
                      ))}
                    </select>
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
