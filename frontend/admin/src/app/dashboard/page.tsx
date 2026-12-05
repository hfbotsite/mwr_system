"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";

import { apiFetch } from "@/lib/api";
import { CHANNEL_ICONS } from "@/lib/socialIcons";

interface Stats {
  scope: string;
  users_total: number;
  users_new_7d: number;
  leads_personal: number;
  leads_central: number;
  leads_central_unassigned: number | null;
  teams_total: number;
  share_links_active: number;
  consultations_total: number;
}

interface GeoCounts {
  country_code: string;
  users: number;
}
interface Country {
  code: string;
  name_ru: string;
}

interface SchedulerSummary {
  today_mine: number;
  overdue_mine: number;
  week_mine: number;
  week_subordinates: number;
  today_subordinates: number;
  overdue_subordinates: number;
  has_subordinates: boolean;
}

interface AudienceChannel {
  channel_id: number;
  code: string;
  language: string | null;
  subscribers: number | null;
}

const PRIMARY = "#3056d3";

// Demo widgets (owner request 02.12.2026): PlainAdmin-style demo numbers —
// the system tracks no site visitors per traffic channel yet (ТЗ §4.14).
const AUDIENCE_DEMO = {
  weeks: ["Нед. 1", "Нед. 2", "Нед. 3", "Нед. 4"],
  newVisitors: [420, 510, 380, 610],
  uniqueVisitors: [1850, 2040, 1930, 2380],
};

const TOP_CHANNELS = [
  { source: "Instagram", visitors: 3240, conversion: "3.8%" },
  { source: "Facebook", visitors: 2110, conversion: "2.9%" },
  { source: "Youtube", visitors: 1580, conversion: "4.1%" },
  { source: "Telegram", visitors: 1120, conversion: "5.6%" },
];

interface ContentMixRow {
  category: string;
  label_ru: string;
  count: number;
  actual_pct: number;
  target_pct: number;
  returns: number;
  returns_pct: number;
}
interface ContentMix {
  total: number;
  total_returns: number;
  window_days: number;
  items: ContentMixRow[];
}
interface AudienceSummary {
  bot_users: number;
  qualified_leads: number;
  telegram_available: boolean;
  telegram_error: string | null;
  channels: AudienceChannel[];
}

export default function DashboardPage() {
  const [stats, setStats] = useState<Stats | null>(null);
  const [geo, setGeo] = useState<GeoCounts[]>([]);
  const [countryNames, setCountryNames] = useState<Record<string, string>>({});
  const [error, setError] = useState<string | null>(null);
  // Organizer counters (D-034): null = endpoint unavailable — the blocks hide.
  const [summary, setSummary] = useState<SchedulerSummary | null>(null);
  // Audience categories (D-035): null = unavailable — the block hides.
  const [audience, setAudience] = useState<AudienceSummary | null>(null);
  // Content mix (D-035 Этап D): null = hidden (no analytics:read / no data).
  const [contentMix, setContentMix] = useState<ContentMix | null>(null);
  const leadsChartRef = useRef<HTMLDivElement | null>(null);
  const geoChartRef = useRef<HTMLDivElement | null>(null);
  const audienceChartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    Promise.all([
      apiFetch<Stats>("/api/v1/admin/stats"),
      apiFetch<{ countries: GeoCounts[] }>("/api/v1/analytics/geo").catch(() => ({
        countries: [],
      })),
      apiFetch<Country[]>("/api/v1/countries").catch(() => []),
      // Organizer counters; without access the blocks stay hidden.
      apiFetch<SchedulerSummary>("/api/v1/content/scheduler/tasks/summary").catch(
        () => null,
      ),
      // Audience categories (D-035); without analytics:read — hidden.
      apiFetch<AudienceSummary>("/api/v1/analytics/acquisition").catch(() => null),
      // Content mix vs target shares (D-035 Этап D); without access — hidden.
      apiFetch<ContentMix>("/api/v1/analytics/content-mix?days=30").catch(() => null),
    ])
      .then(([statsResp, geoResp, countries, summaryResp, audienceResp, mixResp]) => {
        setStats(statsResp);
        setGeo(geoResp.countries);
        setCountryNames(
          Object.fromEntries(countries.map((c) => [c.code, c.name_ru])),
        );
        setSummary(summaryResp);
        setAudience(audienceResp);
        setContentMix(mixResp);
        setError(null);
      })
      .catch((e) => setError(e instanceof Error ? e.message : "ошибка"));
  }, []);

  // Charts (Apache ECharts — fixed project stack), PlainAdmin-style cards.
  useEffect(() => {
    if (!stats) return;
    const charts: echarts.ECharts[] = [];

    if (leadsChartRef.current) {
      const leads = echarts.init(leadsChartRef.current);
      leads.setOption({
        tooltip: { trigger: "item" },
        legend: { bottom: 0, textStyle: { color: "#64738b" } },
        series: [
          {
            type: "pie",
            radius: ["55%", "78%"],
            center: ["50%", "44%"],
            itemStyle: { borderRadius: 6, borderColor: "#fff", borderWidth: 2 },
            label: { show: false },
            data: [
              { name: "Personal-лиды", value: stats.leads_personal, itemStyle: { color: PRIMARY } },
              { name: "Central-лиды", value: stats.leads_central, itemStyle: { color: "#7fb0f5" } },
            ],
          },
        ],
      });
      charts.push(leads);
    }

    if (geoChartRef.current && geo.length > 0) {
      const sorted = [...geo].sort((a, b) => b.users - a.users).slice(0, 8);
      const bar = echarts.init(geoChartRef.current);
      bar.setOption({
        grid: { left: 8, right: 16, top: 8, bottom: 8, containLabel: true },
        xAxis: {
          type: "category",
          data: sorted.map((c) => c.country_code),
          axisLine: { lineStyle: { color: "#e5e9f2" } },
          axisLabel: { color: "#64738b" },
        },
        yAxis: {
          type: "value",
          minInterval: 1,
          axisLabel: { color: "#64738b" },
          splitLine: { lineStyle: { color: "#eef1f9" } },
        },
        tooltip: {
          // Full Russian country name on hover; the axis keeps ISO codes.
          formatter: (p: { name: string; value: number }) =>
            `${countryNames[p.name] ?? p.name}: ${p.value} польз.`,
        },
        series: [
          {
            type: "bar",
            barWidth: 26,
            itemStyle: { color: PRIMARY, borderRadius: [4, 4, 0, 0] },
            data: sorted.map((c) => c.users),
          },
        ],
      });
      charts.push(bar);
    }

    if (audienceChartRef.current) {
      const audience = echarts.init(audienceChartRef.current);
      audience.setOption({
        grid: { left: 8, right: 16, top: 28, bottom: 8, containLabel: true },
        legend: {
          top: 0,
          itemWidth: 14,
          textStyle: { color: "#64738b" },
        },
        tooltip: { trigger: "axis" },
        xAxis: {
          type: "category",
          boundaryGap: false,
          data: AUDIENCE_DEMO.weeks,
          axisLine: { lineStyle: { color: "#e5e9f2" } },
          axisLabel: { color: "#64738b" },
        },
        yAxis: {
          type: "value",
          axisLabel: { color: "#64738b" },
          splitLine: { lineStyle: { color: "#eef1f9" } },
        },
        series: [
          {
            name: "Новые посетители",
            type: "line",
            smooth: true,
            symbolSize: 6,
            data: AUDIENCE_DEMO.newVisitors,
            itemStyle: { color: PRIMARY },
            lineStyle: { width: 2.5 },
            areaStyle: { opacity: 0.08 },
          },
          {
            name: "Уникальные посетители",
            type: "line",
            smooth: true,
            symbolSize: 6,
            data: AUDIENCE_DEMO.uniqueVisitors,
            itemStyle: { color: "#7fb0f5" },
            lineStyle: { width: 2.5 },
            areaStyle: { opacity: 0.08 },
          },
        ],
      });
      charts.push(audience);
    }

    const onResize = () => charts.forEach((c) => c.resize());
    window.addEventListener("resize", onResize);
    return () => {
      window.removeEventListener("resize", onResize);
      charts.forEach((c) => c.dispose());
    };
  }, [stats, geo, countryNames]);

  if (error) return <div className="text-destructive">{error}</div>;
  if (!stats) return <div className="text-muted-foreground">Загрузка…</div>;

  const statCards: { label: string; value: string | number; hint: string }[] = [
    { label: "Пользователи", value: stats.users_total, hint: "всего в системе" },
    { label: "Новые пользователи", value: stats.users_new_7d, hint: "за последние 7 дней" },
    { label: "Personal-лиды", value: stats.leads_personal, hint: "закреплены за партнёрами" },
    { label: "Central-лиды", value: stats.leads_central, hint: "общий пул" },
    {
      label: "Central-пул",
      value: stats.leads_central_unassigned ?? "—",
      hint: "не распределено",
    },
    { label: "Команды", value: stats.teams_total, hint: "всего" },
    { label: "Активные ссылки", value: stats.share_links_active, hint: "share links" },
    { label: "Консультации", value: stats.consultations_total, hint: "всего" },
  ];

  return (
    <div className="space-y-5">
      {/* Organizer blocks (D-034): tasks assigned to me (left) and to the
          subordinates (right, hidden without managed teams) — both link to
          the scheduler organizer. */}
      {summary && (
        <div className="grid grid-cols-2 gap-4">
          <Link
            href="/scheduler"
            className="rounded-lg border bg-card p-4 shadow-sm transition-colors hover:border-primary"
            title="Перейти в органайзер планировщика"
          >
            <h2 className="mb-2 font-semibold">Задачи мне</h2>
            <div className="flex items-baseline gap-6">
              <div>
                <div className="text-3xl font-bold text-primary">
                  {summary.today_mine}
                </div>
                <div className="text-xs text-muted-foreground">на сегодня</div>
              </div>
              <div>
                <div className="text-3xl font-bold text-foreground">
                  {summary.week_mine}
                </div>
                <div className="text-xs text-muted-foreground">до конца недели</div>
              </div>
              <div>
                <div className="text-3xl font-bold text-destructive">
                  {summary.overdue_mine}
                </div>
                <div className="text-xs text-muted-foreground">просрочено</div>
              </div>
            </div>
            <div className="mt-2 text-xs text-muted-foreground">
              органайзер планировщика →
            </div>
          </Link>
          {summary.has_subordinates && (
            <Link
              href="/scheduler"
              className="rounded-lg border bg-card p-4 shadow-sm transition-colors hover:border-primary"
              title="Перейти в органайзер планировщика"
            >
              <h2 className="mb-2 font-semibold">Задачи подчиненных</h2>
              <div className="flex items-baseline gap-6">
                <div>
                  <div className="text-3xl font-bold text-primary">
                    {summary.today_subordinates}
                  </div>
                  <div className="text-xs text-muted-foreground">на сегодня</div>
                </div>
                <div>
                  <div className="text-3xl font-bold text-foreground">
                    {summary.week_subordinates}
                  </div>
                  <div className="text-xs text-muted-foreground">до конца недели</div>
                </div>
                <div>
                  <div className="text-3xl font-bold text-destructive">
                    {summary.overdue_subordinates}
                  </div>
                  <div className="text-xs text-muted-foreground">просрочено</div>
                </div>
              </div>
              <div className="mt-2 text-xs text-muted-foreground">
                органайзер планировщика →
              </div>
            </Link>
          )}
        </div>
      )}
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {statCards.map((card) => (
          <div
            key={card.label}
            className="rounded-lg border bg-card p-4 shadow-sm"
          >
            <div className="text-3xl font-bold text-foreground">{card.value}</div>
            <div className="mt-1 text-sm font-medium text-foreground">{card.label}</div>
            <div className="text-xs text-muted-foreground">{card.hint}</div>
          </div>
        ))}
      </div>

      {/* Audience categories (D-035): Channel Audience (live Telegram
          count per channel), Bot Users, Qualified Leads — model §3. */}
      {audience && (
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Аудитория</h2>
          {audience.telegram_error && (
            <div className="mb-2 text-xs text-muted-foreground">
              {audience.telegram_error}
            </div>
          )}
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
          <div className="mt-3 grid grid-cols-2 gap-4">
            <div className="rounded-lg border p-3">
              <div className="text-3xl font-bold text-primary">
                {audience.bot_users}
              </div>
              <div className="text-sm text-muted-foreground">
                Bot Users — запустили бота
              </div>
            </div>
            <div className="rounded-lg border p-3">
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
      {/* Content model (D-035 §4, Этап D): editorial mix of delivered
          publications per category vs target shares, last 30 days. */}
      {contentMix && (
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">
            Контентная модель канала{" "}
            <span className="text-sm font-normal text-muted-foreground">
              (за {contentMix.window_days} дней, публикаций: {contentMix.total}
              , возвратов в бота: {contentMix.total_returns})
            </span>
          </h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Категория</th>
                <th className="py-2 text-right">Публикаций</th>
                <th className="py-2 text-right">Факт</th>
                <th className="py-2 text-right">Цель</th>
                <th className="py-2 text-right">Возвратов</th>
                <th className="py-2">Распределение</th>
              </tr>
            </thead>
            <tbody>
              {contentMix.items.map((row) => (
                <tr key={row.category} className="border-b">
                  <td className="py-2 font-medium">{row.label_ru}</td>
                  <td className="py-2 text-right">{row.count}</td>
                  <td className="py-2 text-right">{row.actual_pct}%</td>
                  <td className="py-2 text-right text-muted-foreground">
                    {row.target_pct}%
                  </td>
                  <td
                    className="py-2 text-right"
                    title="Переходы в бота по CTA-ссылкам публикаций категории (доля от всех возвратов). Окно применяется ко времени перехода: публикация, доставленная раньше, всё ещё собирает возвраты внутри периода — поэтому возможны возвраты при нуле публикаций"
                  >
                    {row.returns} ({row.returns_pct}%)
                  </td>
                  <td className="w-1/3 py-2">
                    <div className="h-2 w-full overflow-hidden rounded bg-muted">
                      <div
                        className="h-2 rounded bg-primary"
                        style={{ width: `${Math.min(row.actual_pct, 100)}%` }}
                      />
                    </div>
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Лиды по типам</h2>
          <div ref={leadsChartRef} className="h-72" />
        </div>
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Пользователи по странам (топ-8)</h2>
          {geo.length > 0 ? (
            <div ref={geoChartRef} className="h-72" />
          ) : (
            <div className="flex h-72 items-center justify-center text-sm text-muted-foreground">
              Данных по странам пока нет
            </div>
          )}
        </div>
      </div>
      {/* Bottom row (owner request 02.12.2026): PlainAdmin-style widgets.
          The numbers are demo data — the system tracks no visitors per
          traffic channel yet (Performance Feedback, ТЗ §4.14). */}
      <div className="grid gap-4 lg:grid-cols-2">
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Топ каналов визитов</h2>
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="py-2">Источник</th>
                <th className="py-2 text-right">Посетители</th>
                <th className="py-2 text-right">Конверсия</th>
              </tr>
            </thead>
            <tbody>
              {TOP_CHANNELS.map((c) => (
                <tr
                  key={c.source}
                  className="border-b transition-colors hover:bg-accent/40"
                  title="Демо-данные: аналитика трафика появится в Performance Feedback (ТЗ §4.14)"
                >
                  <td className="py-2 font-medium">
                    <span className="inline-flex items-center gap-2">
                      {CHANNEL_ICONS[c.source] && (
                        <svg
                          viewBox="0 0 24 24"
                          className="h-5 w-5 shrink-0"
                          fill={CHANNEL_ICONS[c.source].color}
                          aria-hidden="true"
                        >
                          <path d={CHANNEL_ICONS[c.source].path} />
                        </svg>
                      )}
                      {c.source}
                    </span>
                  </td>
                  <td className="py-2 text-right">{c.visitors}</td>
                  <td className="py-2 text-right">{c.conversion}</td>
                </tr>
              ))}
            </tbody>
          </table>
          <div className="mt-2 text-xs text-muted-foreground">Демо-данные</div>
        </div>
        <div className="rounded-lg border bg-card p-4 shadow-sm">
          <h2 className="mb-2 font-semibold">Обзор аудитории</h2>
          <div className="mb-2 flex gap-6 text-sm">
            <div>
              <div className="text-xs text-muted-foreground">Новые посетители</div>
              <div className="text-green-600">+25.55%</div>
            </div>
            <div>
              <div className="text-xs text-muted-foreground">Уникальные посетители</div>
              <div className="text-destructive">−2.05%</div>
            </div>
          </div>
          <div ref={audienceChartRef} className="h-64" />
          <div className="mt-1 text-xs text-muted-foreground">Демо-данные</div>
        </div>
      </div>
    </div>
  );
}
