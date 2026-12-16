export type Day = { at: string; rating: number; read: boolean };

/** Rating by calendar day, so a graph spaces its points by time: each day's highest rating, and a day with no read holding
 *  the rating before it (`read` false). The day is the date the server stored the read under. */
export function daily(points: { at: string; rating: number }[]): Day[] {
  const best = new Map<string, number>();
  for (const p of points) {
    const at = String(p.at ?? "").slice(0, 10);
    if (!/^\d{4}-\d{2}-\d{2}$/.test(at) || !(p.rating > 0)) continue;
    best.set(at, Math.max(best.get(at) ?? 0, p.rating));
  }
  const days = [...best.keys()].sort();
  if (!days.length) return [];
  const out: Day[] = [];
  const end = Date.parse(`${days[days.length - 1]}T00:00:00Z`);
  let rating = 0;
  for (let t = Date.parse(`${days[0]}T00:00:00Z`); t <= end; t += 86_400_000) {
    const at = new Date(t).toISOString().slice(0, 10);
    const read = best.has(at);
    if (read) rating = best.get(at)!;
    out.push({ at, rating, read });
  }
  return out;
}
