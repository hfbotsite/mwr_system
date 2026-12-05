// Account statuses of a user (owner decision 2026-12-01, D-030). A
// non-active account cannot sign in and its sessions stop resolving on the
// next request (backend auth); the status itself is changed from the
// «Статус» column of /users.
export const USER_STATUS_RU: Record<string, string> = {
  active: "Активен",
  blocked: "Заблокирован",
  archived: "Архив",
};

export const USER_STATUSES = Object.keys(USER_STATUS_RU);

export function userStatusLabel(status: string): string {
  // hasOwnProperty lookup: a plain `[status]` read would return prototype
  // members for keys like "constructor".
  return Object.prototype.hasOwnProperty.call(USER_STATUS_RU, status)
    ? USER_STATUS_RU[status]
    : status;
}

export function userStatusClass(status: string): string {
  switch (status) {
    case "active":
      return "text-green-600";
    case "blocked":
      return "text-destructive";
    case "archived":
      return "text-muted-foreground";
    default:
      return "";
  }
}
