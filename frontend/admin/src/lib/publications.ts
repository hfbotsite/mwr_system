// D-062 (owner, 08.12.2026): «Отправить повторно» creates a NEW publication
// row for a post that was already delivered. The lists show one line per
// post and channel — the newest row. When any row of the group was
// delivered and the newest one is not a failure, the post counts as
// published; a failed or blocked repeat stays visible with its own status.
export function collapseResends<
  T extends {
    id: number;
    content_item_id: number;
    translation_id?: number | null;
    channel_id: number;
    status: string;
  },
>(pubs: T[]): T[] {
  const groups = new Map<string, T[]>();
  for (const p of pubs) {
    const key = `${p.content_item_id}:${p.translation_id ?? 0}:${p.channel_id}`;
    groups.set(key, [...(groups.get(key) ?? []), p]);
  }
  const shown: T[] = [];
  for (const rows of groups.values()) {
    const newest = rows.reduce((a, b) => (b.id > a.id ? b : a));
    const delivered = rows.some((r) => r.status === "published");
    if (rows.length > 1 && delivered && newest.status === "approved") {
      shown.push({ ...newest, status: "published" });
    } else {
      shown.push(newest);
    }
  }
  return shown.sort((a, b) => a.id - b.id);
}
