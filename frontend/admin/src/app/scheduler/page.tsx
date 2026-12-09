/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount (auth-gated admin page) */
"use client";

import { useCallback, useEffect, useMemo, useRef, useState } from "react";

import { apiFetch, hasPermission as hasPermissionStatic, usePermission } from "@/lib/api";

interface Channel {
  id: number;
  code: string;
  kind: string;
  chat_id: string;
  language: string | null;
  is_active: boolean;
  publish_from: string | null;
  publish_to: string | null;
}

interface Task {
  id: number;
  title: string;
  note: string | null;
  task_date: string; // YYYY-MM-DD
  task_time: string | null; // "HH:MM:SS" (D-065), null = a system task
  channel_id: number | null;
  is_done: boolean;
  created_at: string;
  created_by: number | null;
  assignee_user_id: number | null;
  assignee_role_code: string | null;
  assignee_user_name: string | null;
  assignee_role_name: string | null;
}

interface UserOption {
  id: number;
  label: string;
}

interface RoleOption {
  code: string;
  name_ru: string | null;
}

/** Is the channel inside its delivery window right now (UTC)? */
function inWindow(c: Channel): boolean {
  // Also treats undefined (old API builds without the field) as
  // round-the-clock — never crash on a stale backend.
  if (!c.publish_from || !c.publish_to) return true;
  const now = new Date();
  const utc = now.getUTCHours() * 60 + now.getUTCMinutes();
  const [fh, fm] = c.publish_from.split(":").map(Number);
  const [th, tm] = c.publish_to.split(":").map(Number);
  return utc >= fh * 60 + fm && utc < th * 60 + tm;
}

// Prepositional case for the «задач в …» counter (the calendar header shows
// the month name inside the panel date line instead).
const MONTHS_RU_IN = [
  "январе", "феврале", "марте", "апреле", "мае", "июне",
  "июле", "августе", "сентябре", "октябре", "ноябре", "декабре",
];
// Nominative with a capital letter for the «Месяц, год» header.
const MONTHS_NOM = [
  "Январь", "Февраль", "Март", "Апрель", "Май", "Июнь",
  "Июль", "Август", "Сентябрь", "Октябрь", "Ноябрь", "Декабрь",
];
const WEEKDAYS_RU = ["Пн", "Вт", "Ср", "Чт", "Пт", "Сб", "Вс"];

function pad(n: number): string {
  return String(n).padStart(2, "0");
}

function toISO(d: Date): string {
  return `${d.getFullYear()}-${pad(d.getMonth() + 1)}-${pad(d.getDate())}`;
}

// D-065: the API sends "HH:MM:SS"; people read "HH:MM".
function ruTime(value: string | null): string {
  return value ? value.slice(0, 5) : "";
}

function ruDate(iso: string): string {
  const [y, m, d] = iso.split("-").map(Number);
  return new Date(y, m - 1, d).toLocaleDateString("ru-RU", {
    day: "numeric",
    month: "long",
    year: "numeric",
    weekday: "long",
  });
}

interface Cell {
  iso: string;
  day: number;
  inMonth: boolean;
  isToday: boolean;
}

/** Six-week (42 cells) Monday-first grid covering the viewed month. */
function monthCells(year: number, month: number): Cell[] {
  const todayISO = toISO(new Date());
  const offset = (new Date(year, month, 1).getDay() + 6) % 7;
  const cells: Cell[] = [];
  for (let i = 0; i < 42; i++) {
    const d = new Date(year, month, 1 - offset + i);
    const iso = toISO(d);
    cells.push({ iso, day: d.getDate(), inMonth: d.getMonth() === month, isToday: iso === todayISO });
  }
  return cells;
}

interface TaskForm {
  mode: "create" | "edit";
  id: number | null;
  title: string;
  date: string;
  time: string; // HH:MM (D-065)
  note: string;
  channel: string;
  assigneeUser: string; // "" = без исполнителя, "me" = себе, иначе id
  assigneeRole: string; // код роли или ""
}

export default function SchedulerPage() {
  const [channels, setChannels] = useState<Channel[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [message, setMessage] = useState<string | null>(null);
  const [drafts, setDrafts] = useState<Record<number, { from: string; to: string }>>({});
  const [saving, setSaving] = useState<number | null>(null);
  const canManage = usePermission("content:manage");
  const canTeam = usePermission("teams:manage");

  // Organizer (D-033, owner request 02.12.2026).
  const [tasks, setTasks] = useState<Task[] | null>(null);
  const [tasksError, setTasksError] = useState<string | null>(null);
  // SSR-safe (review D-033 P1): the calendar mounts with placeholders and
  // computes today's date only after hydration — a server-rendered Date
  // would mismatch (same class as the usePermission server snapshot).
  const [view, setView] = useState<{ year: number; month: number } | null>(null);
  const [selectedDate, setSelectedDate] = useState<string | null>(null);
  const [selectedTask, setSelectedTask] = useState<Task | null>(null);
  const [form, setForm] = useState<TaskForm | null>(null);
  const [deletingTask, setDeletingTask] = useState<Task | null>(null);
  const [busyTask, setBusyTask] = useState(false);
  // Assignees (D-034): my id for self-assignment, the users reference for
  // holders of users:read, the roles reference for role assignment. The
  // write rights themselves are content:manage (owner/CM) and, for team
  // managers, teams:manage checked server-side.
  const [meId, setMeId] = useState<number | null>(null);
  const [usersList, setUsersList] = useState<UserOption[]>([]);
  const [rolesList, setRolesList] = useState<RoleOption[]>([]);

  const load = useCallback(async () => {
    try {
      const rows = await apiFetch<Channel[]>("/api/v1/content/channels");
      setChannels(rows);
      setDrafts(
        Object.fromEntries(
          rows.map((c) => [
            c.id,
            {
              from: (c.publish_from ?? "00:00").slice(0, 5),
              to: (c.publish_to ?? "00:00").slice(0, 5),
            },
          ]),
        ),
      );
      setError(null);
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    }
  }, []);

  const grid = useMemo(
    () => (view ? monthCells(view.year, view.month) : []),
    [view],
  );

  // Tasks for the visible grid span (6 weeks cover neighbouring-month edges).
  const loadTasksSeq = useRef(0);
  const loadTasks = useCallback(async () => {
    if (grid.length === 0) {
      setTasks([]);
      return;
    }
    const seq = ++loadTasksSeq.current;
    try {
      const rows = await apiFetch<Task[]>(
        `/api/v1/content/scheduler/tasks?from=${grid[0].iso}&to=${grid[grid.length - 1].iso}`,
      );
      if (seq !== loadTasksSeq.current) return;
      setTasks(rows);
      setTasksError(null);
    } catch (e) {
      if (seq !== loadTasksSeq.current) return;
      // The calendar still renders without tasks (e.g. no content:read).
      setTasks([]);
      setTasksError(e instanceof Error ? e.message : "ошибка");
    }
  }, [grid]);

  useEffect(() => {
    void load();
  }, [load]);

  // Today's date only after hydration. ?date=YYYY-MM-DD deep link
  // (D-038: the dashboard overdue-tasks widget opens the organizer at the
  // task's date) — an out-of-range value falls back to today.
  useEffect(() => {
    const raw = new URLSearchParams(window.location.search).get("date");
    const parsed = raw ? new Date(`${raw}T00:00:00`) : null;
    const n = parsed && !Number.isNaN(parsed.getTime()) ? parsed : new Date();
    setView({ year: n.getFullYear(), month: n.getMonth() });
    setSelectedDate(toISO(n));
  }, []);

  // Assignee references (D-034): my id — always; the users list only with
  // users:read; the roles list only with roles:read (role assignment is
  // owner/content-manager only).
  useEffect(() => {
    apiFetch<{ id: number }>("/api/v1/auth/me")
      .then((me) => setMeId(me.id))
      .catch(() => setMeId(null));
    if (hasPermissionStatic("users:read")) {
      apiFetch<{ items: { id: number; display_name: string | null; email: string | null; telegram_username: string | null }[] }>(
        "/api/v1/users?limit=200",
      )
        .then((r) =>
          setUsersList(
            r.items.map((u) => ({
              id: u.id,
              label:
                u.display_name ??
                (u.telegram_username ? `@${u.telegram_username}` : (u.email ?? `#${u.id}`)),
            })),
          ),
        )
        .catch(() => setUsersList([]));
    }
    if (hasPermissionStatic("roles:read")) {
      apiFetch<RoleOption[]>("/api/v1/roles")
        .then((rows) =>
          setRolesList(rows.map((r) => ({ code: r.code, name_ru: r.name_ru }))),
        )
        .catch(() => setRolesList([]));
    }
  }, []);

  useEffect(() => {
    void loadTasks();
  }, [loadTasks]);

  const tasksByDate = useMemo(() => {
    const map = new Map<string, Task[]>();
    (tasks ?? []).forEach((t) => {
      const arr = map.get(t.task_date) ?? [];
      arr.push(t);
      map.set(t.task_date, arr);
    });
    return map;
  }, [tasks]);

  const monthPrefix = view ? `${view.year}-${pad(view.month + 1)}` : "";
  const monthCount = view
    ? (tasks ?? []).filter((t) => t.task_date.startsWith(monthPrefix)).length
    : 0;

  function channelCode(id: number | null): string {
    if (id === null) return "";
    return channels?.find((c) => c.id === id)?.code ?? `#${id}`;
  }

  async function submitTask() {
    if (!form) return;
    setBusyTask(true);
    try {
      const assigneeUserId =
        form.assigneeUser === ""
          ? null
          : form.assigneeUser === "me"
            ? meId
            : Number(form.assigneeUser);
      const payload = {
        title: form.title,
        task_date: form.date,
        task_time: form.time,
        note: form.note,
        channel_id: form.channel ? Number(form.channel) : null,
        assignee_user_id: assigneeUserId,
        assignee_role_code: form.assigneeRole || null,
      };
      if (form.mode === "edit" && form.id !== null) {
        await apiFetch(`/api/v1/content/scheduler/tasks/${form.id}`, {
          method: "PATCH",
          body: JSON.stringify(payload),
        });
        setMessage("Задача обновлена");
      } else {
        await apiFetch("/api/v1/content/scheduler/tasks", {
          method: "POST",
          body: JSON.stringify({
            ...payload,
            note: form.note || undefined,
            channel_id: form.channel ? Number(form.channel) : undefined,
          }),
        });
        setMessage("Задача добавлена в календарь");
      }
      setError(null);
      setForm(null);
      setSelectedTask(null);
      await loadTasks();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusyTask(false);
    }
  }

  async function toggleDone(t: Task) {
    if (busyTask) return;
    setBusyTask(true);
    try {
      await apiFetch(`/api/v1/content/scheduler/tasks/${t.id}`, {
        method: "PATCH",
        body: JSON.stringify({ is_done: !t.is_done }),
      });
      setSelectedTask(null);
      await loadTasks();
    } catch (e) {
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusyTask(false);
    }
  }

  async function deleteTask(id: number) {
    if (busyTask) return;
    setBusyTask(true);
    try {
      await apiFetch(`/api/v1/content/scheduler/tasks/${id}`, { method: "DELETE" });
      setMessage("Задача удалена");
      setDeletingTask(null);
      setSelectedTask(null);
      await loadTasks();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setBusyTask(false);
    }
  }

  async function saveWindow(c: Channel) {
    const draft = drafts[c.id];
    setSaving(c.id);
    try {
      await apiFetch(`/api/v1/content/channels/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({
          publish_from: `${draft.from}:00`,
          publish_to: `${draft.to}:00`,
        }),
      });
      setMessage(`Окно канала ${c.code} сохранено (UTC)`);
      setError(null);
      await load();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setSaving(null);
    }
  }

  async function clearWindow(c: Channel) {
    setSaving(c.id);
    try {
      await apiFetch(`/api/v1/content/channels/${c.id}`, {
        method: "PATCH",
        body: JSON.stringify({ publish_from: "00:00:00", publish_to: "23:59:59" }),
      });
      setMessage(`Канал ${c.code}: круглосуточная доставка`);
      setError(null);
      await load();
    } catch (e) {
      setMessage(null);
      setError(e instanceof Error ? e.message : "ошибка");
    } finally {
      setSaving(null);
    }
  }

  const selectedDayTasks = tasksByDate.get(selectedDate ?? "") ?? [];

  return (
    <div className="space-y-4">
      <h1 className="text-xl font-semibold">Органайзер</h1>
      {error && <div className="text-destructive">{error}</div>}
      {message && <div className="text-sm text-green-600">{message}</div>}

      {/* Органайзер (D-033): календарь + панель задач — перед блоком с
          окнами доставки (запрос владельца 02.12.2026). */}
      <section className="rounded-lg border bg-card p-4 shadow-sm">
        <div className="flex flex-wrap items-center gap-2">
          <div className="flex flex-wrap items-center gap-3">
            <span className="font-semibold">Календарь публикаций</span>
            {view && (
              // Fixed width: the «Сегодня» button and the ‹ › controls must
              // not shift when the month name / counter text gets shorter
              // or longer (owner request).
              <span className="inline-block w-52 whitespace-nowrap text-sm font-normal text-muted-foreground">
                задач в {MONTHS_RU_IN[view.month]}: {monthCount}
              </span>
            )}
            <div className="flex gap-2">
            <button
              className="rounded border px-2 py-1 text-sm hover:bg-accent"
              title="Предыдущий месяц"
              onClick={() => {
                if (!view) return;
                const y = view.month === 0 ? view.year - 1 : view.year;
                const m = view.month === 0 ? 11 : view.month - 1;
                setView({ year: y, month: m });
                // Keep the panel meaningful: select the 1st of the viewed month.
                setSelectedDate(toISO(new Date(y, m, 1)));
                setSelectedTask(null);
                setForm(null);
              }}
            >
              ‹
            </button>
            <button
              className="rounded border px-3 py-1 text-sm hover:bg-accent"
              onClick={() => {
                const n = new Date();
                setView({ year: n.getFullYear(), month: n.getMonth() });
                setSelectedDate(toISO(n));
                setSelectedTask(null);
                setForm(null);
              }}
            >
              Сегодня
            </button>
            <button
              className="rounded border px-2 py-1 text-sm hover:bg-accent"
              title="Следующий месяц"
              onClick={() => {
                if (!view) return;
                const y = view.month === 11 ? view.year + 1 : view.year;
                const m = view.month === 11 ? 0 : view.month + 1;
                setView({ year: y, month: m });
                setSelectedDate(toISO(new Date(y, m, 1)));
                setSelectedTask(null);
                setForm(null);
              }}
            >
              ›
            </button>
            </div>
          </div>
          <h2 className="ml-[100px] font-semibold">
            {view ? `${MONTHS_NOM[view.month]}, ${view.year}` : ""}
          </h2>
        </div>
        <div className="mt-3 grid gap-4 lg:grid-cols-3">
          {view && selectedDate ? (
            <>
          <div className="lg:col-span-2">
            <table className="w-full table-fixed border-collapse text-sm">
              <thead>
                <tr>
                  {WEEKDAYS_RU.map((d) => (
                    <th key={d} className="border-b py-2 text-center text-xs text-muted-foreground">
                      {d}
                    </th>
                  ))}
                </tr>
              </thead>
              <tbody>
                {[0, 1, 2, 3, 4, 5].map((w) => (
                  <tr key={w}>
                    {grid.slice(w * 7, w * 7 + 7).map((c) => {
                      const dayTasks = tasksByDate.get(c.iso) ?? [];
                      const isSelected = c.iso === selectedDate;
                      const dayTitle =
                        dayTasks.length > 0
                          ? dayTasks.map((t) => `${t.title}${t.note ? ` — ${t.note}` : ""}`).join("\n")
                          : "Нет задач — нажмите, чтобы запланировать";
                      return (
                        <td
                          key={c.iso}
                          className={`h-24 cursor-pointer border p-1 align-top transition-colors ${
                            c.inMonth ? "" : "text-muted-foreground/50"
                          } ${isSelected ? "bg-primary/10" : "hover:bg-accent/40"}`}
                          title={dayTitle}
                          onClick={() => {
                            setSelectedDate(c.iso);
                            setSelectedTask(null);
                            setForm(null);
                          }}
                        >
                          <div className="flex items-center justify-between px-1">
                            <span
                              className={`text-xs ${
                                c.isToday
                                  ? "rounded-full bg-primary px-1.5 font-semibold text-primary-foreground"
                                  : ""
                              }`}
                            >
                              {c.day}
                            </span>
                            {dayTasks.length > 0 && (
                              <span className="text-[10px] text-muted-foreground">
                                {dayTasks.length}
                              </span>
                            )}
                          </div>
                          <div className="mt-1 space-y-0.5 overflow-hidden">
                            {dayTasks.slice(0, 2).map((t) => (
                              <div
                                key={t.id}
                                className={`truncate rounded px-1 py-0.5 text-[11px] ${
                                  t.is_done
                                    ? "bg-secondary text-muted-foreground line-through"
                                    : t.task_date < toISO(new Date())
                                      ? // Overdue (owner request 02.12.2026): pale red.
                                        "bg-red-100 text-red-800"
                                      : "bg-primary/15 text-foreground"
                                }`}
                                title={`${t.title}${t.note ? ` — ${t.note}` : ""}${
                                  t.assignee_user_name || t.assignee_role_name
                                    ? ` — поручено: ${t.assignee_user_name ?? t.assignee_role_name}`
                                    : ""
                                }`}
                                onClick={(e) => {
                                  e.stopPropagation();
                                  setSelectedDate(c.iso);
                                  setSelectedTask(t);
                                  setForm(null);
                                }}
                              >
                                {t.task_time && (
                                  <span className="text-[10px] text-muted-foreground">
                                    {ruTime(t.task_time)}{" "}
                                  </span>
                                )}
                                {t.title}
                              </div>
                            ))}
                            {dayTasks.length > 2 && (
                              <div className="px-1 text-[10px] text-muted-foreground">
                                +{dayTasks.length - 2} ещё
                              </div>
                            )}
                          </div>
                        </td>
                      );
                    })}
                  </tr>
                ))}
              </tbody>
            </table>
            <p className="mt-2 text-xs text-muted-foreground">
              Нажмите на день, чтобы запланировать задачу; клик по задаче —
              подробности; наведение — краткое описание. Задачи можно ставить
              и на следующий месяц — листайте календарь стрелками.
            </p>
          </div>
          <div className="space-y-3">
            <h3 className="font-semibold">Органайзер</h3>
            <div className="text-sm text-muted-foreground">{ruDate(selectedDate)}</div>
            {/* Любой авторизованный пользователь может назначить задачу
                себе (D-034) — права объёмом проверяет сервер. */}
            {!form && (
              <button
                className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90"
                onClick={() =>
                  setForm({
                    mode: "create",
                    id: null,
                    title: "",
                    date: selectedDate,
                    time: "",
                    note: "",
                    channel: "",
                    assigneeUser: "me",
                    assigneeRole: "",
                  })
                }
              >
                Назначить задачу
              </button>
            )}
            {selectedTask && !form && (
              <div className="rounded border p-3 text-sm">
                <div className="flex items-start justify-between gap-2">
                  <div className={selectedTask.is_done ? "font-medium line-through text-muted-foreground" : "font-medium"}>
                    {selectedTask.title}
                  </div>
                  <button className="rounded px-1 hover:bg-accent" title="Закрыть" onClick={() => setSelectedTask(null)}>
                    ✕
                  </button>
                </div>
                <div className="mt-1 text-xs text-muted-foreground">
                  {ruDate(selectedTask.task_date)}
                  {selectedTask.task_time && `, ${ruTime(selectedTask.task_time)}`} ·{" "}
                  {selectedTask.is_done ? (
                    "выполнена"
                  ) : selectedTask.task_date < toISO(new Date()) ? (
                    <span className="text-red-600">в работе · просрочена</span>
                  ) : (
                    "в работе"
                  )}
                  {selectedTask.channel_id ? ` · канал ${channelCode(selectedTask.channel_id)}` : ""}
                </div>
                {(selectedTask.assignee_user_name || selectedTask.assignee_role_name) && (
                  <div className="mt-1 text-xs text-muted-foreground">
                    Поручено:{" "}
                    {selectedTask.assignee_user_name ??
                      (selectedTask.assignee_user_id === meId
                        ? "себе"
                        : selectedTask.assignee_user_id
                          ? `#${selectedTask.assignee_user_id}`
                          : null)}
                    {selectedTask.assignee_role_name
                      ? ` · роль ${selectedTask.assignee_role_name}`
                      : ""}
                  </div>
                )}
                {selectedTask.note && (
                  <div className="mt-2 whitespace-pre-wrap text-sm">{selectedTask.note}</div>
                )}
                {(canManage ||
                  meId === selectedTask.assignee_user_id ||
                  meId === selectedTask.created_by ||
                  canTeam) && (
                  <div className="mt-3 flex flex-wrap items-center gap-2">
                    {(canManage || meId === selectedTask.assignee_user_id) && (
                      <button
                        className="rounded border px-2 py-1 text-xs hover:bg-accent"
                        onClick={() => void toggleDone(selectedTask)}
                      >
                        {selectedTask.is_done ? "Вернуть в работу" : "Выполнено"}
                      </button>
                    )}
                    {(canManage || canTeam || meId === selectedTask.created_by) && (
                      <button
                        className="rounded border px-2 py-1 text-xs hover:bg-accent"
                        onClick={() =>
                          setForm({
                            mode: "edit",
                            id: selectedTask.id,
                            title: selectedTask.title,
                            date: selectedTask.task_date,
                            time: ruTime(selectedTask.task_time),
                            note: selectedTask.note ?? "",
                            channel: selectedTask.channel_id ? String(selectedTask.channel_id) : "",
                            assigneeUser: selectedTask.assignee_user_id
                              ? selectedTask.assignee_user_id === meId
                                ? "me"
                                : String(selectedTask.assignee_user_id)
                              : "",
                            assigneeRole: selectedTask.assignee_role_code ?? "",
                          })
                        }
                      >
                        Изменить
                      </button>
                    )}
                    {(canManage || meId === selectedTask.created_by) &&
                      (deletingTask?.id === selectedTask.id ? (
                        <>
                          <span className="text-xs text-muted-foreground">Удалить задачу?</span>
                          <button
                            className="rounded-full bg-destructive px-2 py-1 text-xs text-white hover:opacity-90"
                            onClick={() => void deleteTask(selectedTask.id)}
                          >
                            Да
                          </button>
                          <button
                            className="rounded border px-2 py-1 text-xs hover:bg-accent"
                            onClick={() => setDeletingTask(null)}
                          >
                            Нет
                          </button>
                        </>
                      ) : (
                        <button
                          className="text-xs text-destructive hover:underline"
                          onClick={() => setDeletingTask(selectedTask)}
                        >
                          Удалить
                        </button>
                      ))}
                  </div>
                )}
              </div>
            )}
            {form && (
              <div className="space-y-2 rounded border p-3 text-sm">
                <div className="font-medium">
                  {form.mode === "edit" ? "Изменить задачу" : "Новая задача"}
                </div>
                <input
                  className="w-full rounded border px-2 py-1"
                  placeholder="Что нужно сделать"
                  value={form.title}
                  onChange={(e) => setForm({ ...form, title: e.target.value })}
                />
                <div>
                  <div className="text-xs text-muted-foreground">Дата</div>
                  <input
                    type="date"
                    className="w-full rounded border px-2 py-1"
                    value={form.date}
                    onChange={(e) => setForm({ ...form, date: e.target.value })}
                  />
                </div>
                {/* D-065 (owner): every task has an execution time. */}
                <div>
                  <div className="text-xs text-muted-foreground">Время</div>
                  <input
                    type="time"
                    className="w-full rounded border px-2 py-1"
                    value={form.time}
                    onChange={(e) => setForm({ ...form, time: e.target.value })}
                  />
                </div>
                <textarea
                  className="min-h-16 w-full rounded border px-2 py-1"
                  placeholder="Описание (необязательно)"
                  value={form.note}
                  onChange={(e) => setForm({ ...form, note: e.target.value })}
                />
                <select
                  className="w-full rounded border px-2 py-1"
                  value={form.channel}
                  onChange={(e) => setForm({ ...form, channel: e.target.value })}
                >
                  <option value="">— канал (необязательно) —</option>
                  {(channels ?? []).map((c) => (
                    <option key={c.id} value={String(c.id)}>
                      {c.code}
                    </option>
                  ))}
                </select>
                <select
                  className="w-full rounded border px-2 py-1"
                  value={form.assigneeUser}
                  onChange={(e) => setForm({ ...form, assigneeUser: e.target.value })}
                >
                  <option value="">— без исполнителя —</option>
                  <option value="me">Себе</option>
                  {usersList.map((u) => (
                    <option key={u.id} value={String(u.id)}>
                      {u.label}
                    </option>
                  ))}
                </select>
                {canManage && (
                  <select
                    className="w-full rounded border px-2 py-1"
                    value={form.assigneeRole}
                    onChange={(e) => setForm({ ...form, assigneeRole: e.target.value })}
                  >
                    <option value="">— роль (необязательно) —</option>
                    {rolesList.map((r) => (
                      <option key={r.code} value={r.code}>
                        {r.name_ru ?? r.code}
                      </option>
                    ))}
                  </select>
                )}
                <p className="text-xs text-muted-foreground">
                  Поручить можно себе; руководитель команды — участникам своих
                  команд; владелец — любому пользователю и роли.
                </p>
                <div className="flex gap-2">
                  <button
                    className="rounded-full bg-primary px-3 py-1 text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                    disabled={
                    busyTask ||
                    form.title.trim().length === 0 ||
                    form.date.length !== 10 ||
                    form.time.length !== 5
                  }
                    onClick={() => void submitTask()}
                  >
                    {busyTask ? "…" : "Сохранить"}
                  </button>
                  <button className="rounded-full border px-3 py-1 hover:bg-accent" onClick={() => setForm(null)}>
                    Отмена
                  </button>
                </div>
              </div>
            )}
            <div className="space-y-1">
              <div className="text-xs text-muted-foreground">
                Задачи на выбранную дату ({selectedDayTasks.length}):
              </div>
              {selectedDayTasks.map((t) => (
                <div
                  key={t.id}
                  className={`flex items-center gap-2 rounded border p-2 text-sm hover:bg-accent/40 ${
                    !t.is_done && t.task_date < toISO(new Date())
                      ? "border-red-200 bg-red-50"
                      : ""
                  }`}
                >
                  <input
                    type="checkbox"
                    checked={t.is_done}
                    disabled={!(canManage || meId === t.assignee_user_id)}
                    title={
                      canManage || meId === t.assignee_user_id
                        ? t.is_done
                          ? "Вернуть в работу"
                          : "Отметить выполненной"
                        : "Отметку выполнения ставит исполнитель или владелец"
                    }
                    onChange={() => void toggleDone(t)}
                  />
                  <button
                    className="flex-1 text-left"
                    onClick={() => {
                      setSelectedTask(t);
                      setForm(null);
                    }}
                  >
                    <span className={t.is_done ? "text-muted-foreground line-through" : ""}>
                      {t.task_time && (
                        <span className="text-xs text-muted-foreground">{ruTime(t.task_time)} </span>
                      )}
                      {t.title}
                    </span>
                    {(t.assignee_user_name || t.assignee_role_name) && (
                      <span className="ml-1 text-xs text-muted-foreground">
                        · {t.assignee_user_name ?? t.assignee_role_name}
                      </span>
                    )}
                    {t.channel_id && (
                      <span className="ml-1 text-xs text-muted-foreground">· {channelCode(t.channel_id)}</span>
                    )}
                  </button>
                </div>
              ))}
              {selectedDayTasks.length === 0 && (
                <div className="text-xs text-muted-foreground">На эту дату задач нет.</div>
              )}
            </div>
          </div>
            </>
          ) : (
            <div className="col-span-3 flex h-96 items-center justify-center text-sm text-muted-foreground">
              Загрузка календаря…
            </div>
          )}
        </div>
      </section>

      <p className="max-w-3xl text-sm text-muted-foreground">
        Окно доставки задаётся на канал: бот доставляет одобренные публикации
        только внутри окна (время UTC). Вне окна публикация остаётся в статусе
        «одобрено» и уйдёт при открытии окна. Пустые границы — круглосуточная
        доставка.
      </p>
      {tasksError && (
        <div className="text-xs text-muted-foreground">Органайзер: {tasksError}</div>
      )}
      {channels && (
        <div className="overflow-hidden rounded-lg border bg-card shadow-sm">
          <table className="w-full text-sm">
            <thead>
              <tr className="border-b text-left text-muted-foreground">
                <th className="p-3">Канал</th>
                <th className="p-3">Chat ID</th>
                <th className="p-3">Статус доставки</th>
                <th className="p-3">Окно (UTC)</th>
              </tr>
            </thead>
            <tbody>
              {channels.map((c) => (
                <tr key={c.id} className="border-b">
                  <td className="p-3 font-medium">
                    {c.code}
                    {!c.is_active && (
                      <span className="ml-2 rounded bg-muted px-1.5 py-0.5 text-xs text-muted-foreground">
                        неактивен
                      </span>
                    )}
                  </td>
                  <td className="p-3 text-muted-foreground">{c.chat_id}</td>
                  <td className="p-3">
                    {c.publish_from === null ? (
                      <span className="rounded bg-secondary px-2 py-0.5 text-xs text-secondary-foreground">
                        круглосуточно
                      </span>
                    ) : inWindow(c) ? (
                      <span className="rounded bg-green-100 px-2 py-0.5 text-xs text-green-700">
                        в окне
                      </span>
                    ) : (
                      <span className="rounded bg-amber-100 px-2 py-0.5 text-xs text-amber-700">
                        вне окна
                      </span>
                    )}
                  </td>
                  <td className="p-3">
                    {canManage ? (
                      <div className="flex items-center gap-2">
                        <input
                          type="time"
                          className="rounded border px-2 py-1 text-sm"
                          value={drafts[c.id]?.from ?? ""}
                          onChange={(e) =>
                            setDrafts((d) => ({
                              ...d,
                              [c.id]: { ...d[c.id], from: e.target.value },
                            }))
                          }
                        />
                        <span className="text-muted-foreground">—</span>
                        <input
                          type="time"
                          className="rounded border px-2 py-1 text-sm"
                          value={drafts[c.id]?.to ?? ""}
                          onChange={(e) =>
                            setDrafts((d) => ({
                              ...d,
                              [c.id]: { ...d[c.id], to: e.target.value },
                            }))
                          }
                        />
                        <button
                          className="rounded-full bg-primary px-3 py-1 text-sm text-primary-foreground hover:bg-primary/90 disabled:opacity-50"
                          disabled={saving === c.id}
                          onClick={() => void saveWindow(c)}
                        >
                          {saving === c.id ? "…" : "Сохранить"}
                        </button>
                        {c.publish_from !== null && (
                          <button
                            className="rounded border px-2 py-1 text-xs text-muted-foreground hover:bg-accent disabled:opacity-50"
                            disabled={saving === c.id}
                            onClick={() => void clearWindow(c)}
                          >
                            снять окно
                          </button>
                        )}
                      </div>
                    ) : (
                      <span className="text-muted-foreground">
                        {c.publish_from?.slice(0, 5)} — {c.publish_to?.slice(0, 5)}
                      </span>
                    )}
                  </td>
                </tr>
              ))}
            </tbody>
          </table>
        </div>
      )}
    </div>
  );
}
