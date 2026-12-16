import { internal } from "./internal";

const TTL = 30_000;

// every page's layout asks, so one answer is held for everyone, and a bot that is down is asked again only once the hold runs out
let held: { at: number; holiday: string } | null = null;

/** The holiday theme the whole site wears now, or "" for none. Read on the server so the page arrives already wearing it. */
export async function siteHoliday(): Promise<string> {
  if (held && Date.now() - held.at < TTL) return held.holiday;
  let holiday = held?.holiday ?? "";
  try {
    const upstream = await internal("/internal/holiday", { timeout: 1500 });
    if (upstream.ok) {
      const body = (await upstream.json()) as { holiday?: unknown };
      holiday = typeof body.holiday === "string" ? body.holiday : "";
    }
  } catch {
    /* the page is fine in its usual look */
  }
  held = { at: Date.now(), holiday };
  return holiday;
}
