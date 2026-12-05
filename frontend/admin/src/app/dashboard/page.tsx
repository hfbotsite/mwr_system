"use client";

import Link from "next/link";
import { useEffect, useRef, useState } from "react";
import * as echarts from "echarts";

import { apiFetch } from "@/lib/api";
import { CHANNEL_ICONS } from "@/lib/socialIcons";

interface Stats {
  scope: string;
  period_days: number;
  users_total: number;
  users_new: number;
  leads_personal: number;
  leads_central: number;
  leads_central_unassigned: number | null;
  teams_total: number;
  share_links_active: number;
  bot_returns: number;
  consultations_total: number;
  consultations_new: number;
  consultations_pending: number;
}

type Period = 7 | 30 | 0;
const PERIODS: { value: Period; label: string; hint: string }[] = [
  { value: 7, label: "7 дней", hint: "за 7 дней" },
  { value: 30, label: "30 дней", hint: "за 30 дней" },
  { value: 0, label: "за всё время", hint: "за всё время" },
];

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
  // Display period of every counted element of the dashboard (D-038):
  // «Период отображения» + 7 дней / 30 дней / за всё время.
  const [period, setPeriod] = useState<Period>(7);
  // Team names for the «Команды» tile (owner request 05.12.2026); hidden
  // without teams:read.
  const [teamNames, setTeamNames] = useState<string[] | null>(null);
  // My overdue tasks for the second half of the «Задачи мне» block
  // (owner request 05.12.2026): brief list + deep link to the organizer
  // at the task's date.
  const [overdueTasks, setOverdueTasks] = useState<
    { id: number; title: string; task_date: string }[]
  >([]);
  // Content mix (D-035 Этап D): null = hidden (no analytics:read / no data).
  const [contentMix, setContentMix] = useState<ContentMix | null>(null);
  const leadsChartRef = useRef<HTMLDivElement | null>(null);
  const geoChartRef = useRef<HTMLDivElement | null>(null);
  const audienceChartRef = useRef<HTMLDivElement | null>(null);

  useEffect(() => {
    apiFetch<{ id: number; name: string }[]>("/api/v1/teams")
      .then((rows) => setTeamNames(rows.map((t) => t.name)))
      .catch(() => setTeamNames(null));
  }, []);

  // My overdue tasks (is_done=false, task_date < today, assigned to me
  // directly or via one of my roles — same rule as the summary counter).
  useEffect(() => {
    let cancelled = false;
    (async () => {
      try {
        const me = await apiFetch<{ id: number; roles: string[] }>(
          "/api/v1/auth/me",
        );
        const todayIso = new Date().toISOString().slice(0, 10);
        const rows = await apiFetch<
          {
            id: number;
            title: string;
            task_date: string;
            is_done: boolean;
            assignee_user_id: number | null;
            assignee_role_code: string | null;
            created_by: number | null;
          }[]
        >(`/api/v1/content/scheduler/tasks?to=${todayIso}`);
        if (cancelled) return;
        setOverdueTasks(
          rows
            .filter(
              (t) =>
                !t.is_done &&
                t.task_date < todayIso &&
                (t.assignee_user_id === me.id ||
                  t.created_by === me.id ||
                  (t.assignee_role_code !== null &&
                    me.roles.includes(t.assignee_role_code))),
            )
            .sort((a, b) => a.task_date.localeCompare(b.task_date))
            .slice(0, 3),
        );
      } catch {
        if (!cancelled) setOverdueTasks([]);
      }
    })();
    return () => {
      cancelled = true;
    };
  }, []);

  // Stats refetch when the period changes (D-038).
  useEffect(() => {
    apiFetch<Stats>(`/api/v1/admin/stats?period=${period}`)
      .then((resp) => {
        // Race guard: a late response for the previous period is ignored
        // (period_days echoes the server-computed window).
        if (resp.period_days === period) {
          setStats(resp);
          setError(null);
        }
      })
      .catch((e) => setError(e instanceof Error ? e.message : "ошибка"));
  }, [period]);

  useEffect(() => {
    Promise.all([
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
      .then(([geoResp, countries, summaryResp, audienceResp, mixResp]) => {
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

  const isTeam = stats.scope === "team";
  const periodHint = PERIODS.find((x) => x.value === period)?.hint ?? `за ${period} дн.`;
  const statCards: {
    label: string;
    value: string | number;
    hint: string;
    secondary?: string;
    href?: string;
    title?: string;
    alarm?: boolean;
  }[] = [
    { label: "Пользователи", value: stats.users_total, hint: isTeam ? "в ваших командах" : "всего в системе" },
    { label: "Новые пользователи", value: stats.users_new, hint: periodHint },
    { label: "Personal-лиды", value: stats.leads_personal, hint: "закреплены за партнёрами" },
    { label: "Central-лиды", value: stats.leads_central, hint: "общий пул" },
    {
      label: "Central-пул",
      value: stats.leads_central_unassigned ?? "—",
      hint: "не распределено",
      href: "/leads?pool=central-unassigned",
      title: "Открыть лиды с фильтром «нераспределённые»",
      alarm: (stats.leads_central_unassigned ?? 0) > 0,
    },
    {
      label: "Консультации",
      value: stats.consultations_new,
      hint: periodHint,
      secondary: `ждут подтверждения: ${stats.consultations_pending}`,
      href: "/users?verification=awaiting_confirmation",
      title: "Открыть пользователей с фильтром «ожидают подтверждения»",
    },
    { label: "Активные ссылки", value: stats.share_links_active, hint: "share links" },
    {
      label: "Возвратов в бота",
      value: stats.bot_returns,
      hint: periodHint,
      title: "Переходы в бота по share-ссылкам за период (D-015)",
    },
    // «Команды» lives outside this grid: the owner placed it right after
    // the «Задачи подчиненных» organizer block (and it returns here only
    // when the organizer block is hidden for the role).
    ...(summary
      ? []
      : [
          {
            label: "Команды",
            value: stats.teams_total,
            hint: isTeam ? "ваши команды" : "всего",
          },
        ]),
  ];

  return (
    <div className="space-y-5">
      {/* Organizer blocks (D-034): tasks assigned to me (left) and to the
          subordinates (right, hidden without managed teams) — both link to
          the scheduler organizer. D-038 (owner request): «Команды» takes
          half of the subordinates block's width in the same row. */}
      {summary && (
        <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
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
          {/* Second half of «Задачи мне» (owner request): brief overdue
              tasks; click opens the organizer at the earliest task's date. */}
          <Link
            href={
              overdueTasks.length > 0
                ? `/scheduler?date=${overdueTasks[0].task_date}`
                : "/scheduler"
            }
            className="rounded-lg border bg-card p-4 shadow-sm transition-colors hover:border-primary"
            title="Просроченные задачи — открыть в органайзере"
          >
            <h2 className="mb-2 font-semibold">Просроченные</h2>
            {overdueTasks.length > 0 ? (
              <ul className="space-y-1">
                {overdueTasks.map((t) => (
                  <li key={t.id} className="truncate text-xs" title={t.title}>
                    <span className="font-medium text-destructive">
                      {t.task_date.slice(5)}
                    </span>{" "}
                    <span className="text-foreground">{t.title}</span>
                  </li>
                ))}
              </ul>
            ) : (
              <div className="text-sm text-muted-foreground">
                просроченных нет
              </div>
            )}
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
          {/* «Команды» (owner request 05.12.2026): same row as the
              organizer blocks, half of the subordinates block's width;
              right side — team names and a link to the Teams page. */}
          <div
            className="flex items-center justify-between gap-3 rounded-lg border bg-card p-4 shadow-sm"
          >
            <div className="shrink-0">
              <div className="text-3xl font-bold text-foreground">
                {stats.teams_total}
              </div>
              <div className="mt-1 text-sm font-medium text-foreground">Команды</div>
              <div className="text-xs text-muted-foreground">
                {stats.scope === "team" ? "ваши команды" : "всего"}
              </div>
            </div>
            <div className="min-w-0 flex-1 text-right">
              {teamNames && teamNames.length > 0 ? (
                <div
                  className="truncate text-xs text-muted-foreground"
                  title={teamNames.join(", ")}
                >
                  {teamNames.slice(0, 3).join(", ")}
                  {teamNames.length > 3 && ` +${teamNames.length - 3}`}
                </div>
              ) : (
                teamNames !== null && (
                  <div className="text-xs text-muted-foreground">команд пока нет</div>
                )
              )}
              <Link
                href="/teams"
                className="mt-1 inline-block text-xs font-medium text-primary hover:underline"
                title="Перейти на страницу Команды"
              >
                Команды →
              </Link>
            </div>
          </div>
        </div>
      )}
      {/* Period selector (D-038): «Период отображения» + blue period
          buttons, left in the dashboard header row. */}
      <div className="flex flex-wrap items-center gap-2">
        <span className="text-sm font-medium text-muted-foreground">
          Период отображения:
        </span>
        {PERIODS.map((p) => (
          <button
            key={p.value}
            onClick={() => setPeriod(p.value)}
            className={
              period === p.value
                ? "rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground"
                : "rounded-full bg-primary/10 px-3 py-1 text-sm text-primary hover:bg-primary/20"
            }
            aria-pressed={period === p.value}
          >
            {p.label}
          </button>
        ))}
      </div>
      <div className="grid grid-cols-2 gap-4 lg:grid-cols-4">
        {statCards.map((card) => {
          const body = (
            <>
              <div
                className={`text-3xl font-bold ${card.alarm ? "text-destructive" : "text-foreground"}`}
              >
                {card.value}
              </div>
              <div className="mt-1 text-sm font-medium text-foreground">{card.label}</div>
              <div className="text-xs text-muted-foreground">{card.hint}</div>
              {card.secondary && (
                <div className="mt-1 text-xs font-medium text-primary">
                  {card.secondary}
                </div>
              )}
              {card.alarm && (
                <div className="mt-1 text-xs font-medium text-destructive">
                  требует распределения →
                </div>
              )}
            </>
          );
          const cls = `rounded-lg border bg-card p-4 shadow-sm${
            card.alarm ? " border-destructive" : ""
          }${card.href ? " cursor-pointer transition-colors hover:border-primary" : ""}`;
          return card.href ? (
            <Link key={card.label} href={card.href} className={cls} title={card.title}>
              {body}
            </Link>
          ) : (
            <div key={card.label} className={cls} title={card.title}>
              {body}
            </div>
          );
        })}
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
          {/* D-038: channels / Bot Users / Qualified Leads — one row. */}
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
