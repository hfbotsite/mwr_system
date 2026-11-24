"use client";

import { useEffect, useState } from "react";

import { apiFetch } from "@/lib/api";

interface Overview {
  scope_note?: string;
  users_total: number;
  users_new_7d: number;
  users_new_30d: number;
  leads_total: number;
  leads_personal: number;
  leads_central: number;
  leads_central_unassigned: number | null;
  registrations_confirmed: number;
  memberships_active: number;
  registrations_rejected: number;
  consultations_total: number;
  share_links_active: number;
  publications_published: number;
  publications_blocked: number;
  publications_failed: number;
}

interface FunnelStageRow {
  code: string;
  position: number;
  name_ru: string;
  users_reached: number;
}

interface CampaignRow {
  code: string;
  source: string;
  campaign: string | null;
  referrer_type: string;
  is_active: boolean;
  touches: number;
  leads: number;
  registered_users: number;
  cost_by_currency: Record<string, string>;
  cpc_by_currency: Record<string, string | null>;
  cpl_by_currency: Record<string, string | null>;
}

interface TeamPartner {
  user_id: number;
  display_name: string | null;
  assigned_leads: number;
  consultations: number;
  registered_users: number;
  active_partners_metric: number | null;
}

interface Retention {
  verifications_by_status: Record<string, number>;
  retained_customers_reached: number;
}

function Table({
  head,
  rows,
}: {
  head: string[];
  rows: (string | number)[][];
}) {
  return (
    <table className="w-full text-sm">
      <thead>
        <tr className="border-b text-left text-muted-foreground">
          {head.map((h) => (
            <th key={h} className="py-2">
              {h}
            </th>
          ))}
        </tr>
      </thead>
      <tbody>
        {rows.map((r, i) => (
          <tr key={i} className="border-b">
            {r.map((c, j) => (
              <td key={j} className="py-2">
                {c}
              </td>
            ))}
          </tr>
        ))}
      </tbody>
    </table>
  );
}

export default function ReportsPage() {
  const [overview, setOverview] = useState<Overview | null>(null);
  const [funnels, setFunnels] = useState<Record<string, FunnelStageRow[]> | null>(null);
  const [campaigns, setCampaigns] = useState<CampaignRow[] | null>(null);
  const [totalCosts, setTotalCosts] = useState<Record<string, string> | null>(null);
  const [team, setTeam] = useState<{ partners_count: number; partners: TeamPartner[]; note: string } | null>(null);
  const [retention, setRetention] = useState<Retention | null>(null);
  const [error, setError] = useState<string | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<Overview>("/api/v1/analytics/overview"),
      apiFetch<{ stages: FunnelStageRow[] }>("/api/v1/analytics/funnel/customer"),
      apiFetch<{ stages: FunnelStageRow[] }>("/api/v1/analytics/funnel/partner"),
      apiFetch<{
        links: CampaignRow[];
        total_cost_by_currency: Record<string, string>;
        note: string;
      }>("/api/v1/analytics/campaigns"),
      apiFetch<{ partners_count: number; partners: TeamPartner[]; note: string }>(
        "/api/v1/analytics/team",
      ),
      apiFetch<Retention>("/api/v1/analytics/retention"),
    ])
      .then(([o, fc, fp, c, t, r]) => {
        setOverview(o);
        setFunnels({ customer: fc.stages, partner: fp.stages });
        setCampaigns(c.links);
        setTotalCosts(c.total_cost_by_currency);
        setTeam(t);
        setRetention(r);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "error"));
  }, []);

  if (error) return <div className="text-destructive">{error}</div>;

  return (
    <div className="space-y-6">
      <h1 className="text-xl font-semibold">Reports</h1>
      <div className="text-sm text-muted-foreground">
        Только подтверждённые факты из БД (ТЗ §4.14); null = данных нет.
      </div>

      {overview && (
        <section className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">Overview</h2>
          <Table
            head={["Метрика", "Значение"]}
            rows={Object.entries(overview).map(([k, v]) => [k, v as string | number])}
          />
        </section>
      )}

      {funnels &&
        Object.entries(funnels).map(([ftype, stages]) => (
          <section key={ftype} className="rounded-lg border p-4">
            <h2 className="mb-2 font-medium">Воронка: {ftype}</h2>
            <Table
              head={["№", "Стадия", "Достигли (пользователей)"]}
              rows={stages.map((s) => [s.position, `${s.name_ru} (${s.code})`, s.users_reached])}
            />
          </section>
        ))}

      {campaigns && (
        <section className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">Кампании (Performance Feedback по ссылкам)</h2>
          <Table
            head={["Код", "Источник", "Кампания", "Referrer", "Касания", "Лиды", "Зарегистрировано", "Cost (по валютам)", "CPC/CPL"]}
            rows={campaigns.map((l) => [
              l.code,
              l.source,
              l.campaign ?? "—",
              l.referrer_type,
              l.touches,
              l.leads,
              l.registered_users,
              Object.keys(l.cost_by_currency).length
                ? Object.entries(l.cost_by_currency)
                    .map(([cur, v]) => `${cur} ${v}`)
                    .join(", ")
                : "—",
              Object.entries(l.cpc_by_currency)
                .map(([cur, v]) => `${cur} ${v ?? "—"}`)
                .join(", ") || "—",
            ])}
          />
        </section>
      )}

      {team && (
        <section className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">
            Команда ({team.partners_count} партнёров)
          </h2>
          <Table
            head={["Партнёр", "Назначенные лиды", "Консультации", "Зарегистрировано", "Active Partner"]}
            rows={team.partners.map((p) => [
              p.display_name ?? `#${p.user_id}`,
              p.assigned_leads,
              p.consultations,
              p.registered_users,
              p.active_partners_metric ?? "— (D-011)",
            ])}
          />
          <div className="mt-2 text-xs text-muted-foreground">{team.note}</div>
        </section>
      )}

      {totalCosts && Object.keys(totalCosts).length > 0 && (
        <div className="text-sm text-muted-foreground">
          Всего расходов:{" "}
          {Object.entries(totalCosts)
            .map(([cur, v]) => `${cur} ${v}`)
            .join(", ")}{" "}
          (без пересчёта, D-013 interim)
        </div>
      )}

      {retention && (
        <section className="rounded-lg border p-4">
          <h2 className="mb-2 font-medium">Retention</h2>
          <Table
            head={["Статус верификации", "Фактов"]}
            rows={Object.entries(retention.verifications_by_status)}
          />
          <div className="mt-2 text-sm">
            Retained customers (достигли стадии):{" "}
            {retention.retained_customers_reached}
          </div>
        </section>
      )}
    </div>
  );
}
