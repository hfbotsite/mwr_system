/* eslint-disable react-hooks/set-state-in-effect -- data-fetch-on-mount for the auth-gated admin pages; a fetch library/refactor is out of scope for MVP-007 */
"use client";

import { useCallback, useEffect, useState } from "react";

import { apiFetch, usePermission } from "@/lib/api";

interface Team {
  id: number;
  name: string;
  owner_user_id: number | null;
}

export default function TeamsPage() {
  const [teams, setTeams] = useState<Team[] | null>(null);
  const [name, setName] = useState("");
  const [memberTeam, setMemberTeam] = useState<number | null>(null);
  const [memberUser, setMemberUser] = useState("");
  const [memberRole, setMemberRole] = useState<"manager" | "partner">("partner");
  const [error, setError] = useState<string | null>(null);
  const canManage = usePermission("teams:manage");

  const load = useCallback(async () => {
    try {
      setTeams(await apiFetch<Team[]>("/api/v1/teams"));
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

  async function addMember(teamId: number) {
    try {
      await apiFetch(`/api/v1/teams/${teamId}/members`, {
        method: "POST",
        body: JSON.stringify({ user_id: Number(memberUser), team_role: memberRole }),
      });
      setMemberUser("");
      setMemberTeam(null);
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
        </div>
      )}
      {teams && (
        <table className="w-full text-sm">
          <thead>
            <tr className="border-b text-left text-muted-foreground">
              <th className="py-2">ID</th>
              <th className="py-2">Название</th>
              <th className="py-2">Владелец (user)</th>
              {canManage && <th className="py-2">Добавить участника</th>}
            </tr>
          </thead>
          <tbody>
            {teams.map((t) => (
              <tr key={t.id} className="border-b">
                <td className="py-2">{t.id}</td>
                <td className="py-2">{t.name}</td>
                <td className="py-2">{t.owner_user_id ?? "—"}</td>
                {canManage && (
                  <td className="py-2">
                    {memberTeam === t.id ? (
                      <div className="flex items-center gap-1">
                        <input
                          className="w-24 rounded border px-1 py-0.5"
                          placeholder="ID пользователя"
                          value={memberUser}
                          onChange={(e) => setMemberUser(e.target.value)}
                        />
                        <select
                          className="rounded border px-1 py-0.5"
                          value={memberRole}
                          onChange={(e) => setMemberRole(e.target.value as "manager" | "partner")}
                        >
                          <option value="manager">manager</option>
                          <option value="partner">partner</option>
                        </select>
                        <button className="rounded-full bg-primary px-2 py-0.5 text-primary-foreground hover:bg-primary/90" onClick={() => void addMember(t.id)}>
                          ОК
                        </button>
                        <button className="px-1" onClick={() => setMemberTeam(null)}>
                          ✕
                        </button>
                      </div>
                    ) : (
                      <button className="rounded-full bg-primary px-2 py-0.5 text-primary-foreground hover:bg-primary/90" onClick={() => setMemberTeam(t.id)}>
                        + участник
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
