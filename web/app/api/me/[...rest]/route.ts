import { clientKey, json, readText, sameOrigin } from "@/lib/http";
import { internal, passthrough, unavailable } from "@/lib/internal";
import { apiLimiter } from "@/lib/limiter";
import { currentUser } from "@/lib/session";

type Params = { params: Promise<{ rest: string[] }> };

const SAFE = /^[a-z-]{1,32}$/;
const IMPORT_BYTES = 4 * 1024 * 1024;

function tail(rest: string[]): string | null {
  const parts = rest.filter(Boolean);
  if (!parts.length || !parts.every((p) => SAFE.test(p))) return null;
  return parts.join("/");
}

/** Everything under /api/me/: charts, picks, new, recent, export, refresh status. */
export async function GET(request: Request, { params }: Params) {
  if (!apiLimiter.allow(clientKey(request))) return json(429, { ok: false, error: "rate_limited" });
  const user = currentUser(request);
  if (!user) return json(401, { ok: false, error: "signed_out" });
  const path = tail((await params).rest);
  if (!path) return json(404, { ok: false, error: "not_found" });
  try {
    return passthrough(await internal(`/internal/me/${path}`, { user, query: new URL(request.url).searchParams }));
  } catch {
    return unavailable();
  }
}

/** Refresh (start a score read), unlink, import (a file), stop following Kamaitachi, sharing, the chart speeds, the favorites agreement and a press of a favorites button, beta switches, which third-party sources count as official, a developer's apps, and the one account's
 *  chart-database updates. The bot refuses that last one to everyone else the same way it refuses
 *  the developer page itself, so nothing here has to know who is allowed. */
export async function POST(request: Request, { params }: Params) {
  if (!apiLimiter.allow(clientKey(request))) return json(429, { ok: false, error: "rate_limited" });
  if (!sameOrigin(request)) return json(403, { ok: false, error: "cross_origin" });
  const user = currentUser(request);
  if (!user) return json(401, { ok: false, error: "signed_out" });
  const path = tail((await params).rest);
  if (!path || !["refresh", "unlink", "import", "sharing", "settings", "favorites", "favorites/change", "beta", "beta/feedback", "admin/update", "admin/delete-feedback", "kamaitachi/unfollow", "kamaitachi/sources", "apps", "apps/update", "apps/secret", "apps/review", "apps/delete", "apps/icon", "admin/control"].includes(path))
    return json(404, { ok: false, error: "not_found" });
  let body: unknown = {};
  if (path === "unlink" || path === "sharing" || path === "settings" || path === "favorites" || path === "favorites/change" || path === "beta" || path === "beta/feedback" || path === "admin/update" || path === "admin/delete-feedback" || path === "admin/control" || path === "kamaitachi/sources" || path.startsWith("apps")) {
    // an app is a few short fields and its picture is up to 256 KB as base64, so anything bigger is not from the page
    const text = await readText(request, path === "apps/icon" ? 400_000 : (path.startsWith("apps") || path === "admin/control" || path === "unlink" || path === "favorites/change" || path === "kamaitachi/sources") ? 8192 : 65536);
    if (text === null) return json(413, { ok: false, error: "too_large" });
    try {
      body = JSON.parse(text);
    } catch {
      return json(400, { ok: false, error: "bad_json" });
    }
    // the bot reads every one of these as a set of named fields
    if (!body || typeof body !== "object" || Array.isArray(body)) return json(400, { ok: false, error: "bad_json" });
  }
  if (path === "import") {
    const text = await readText(request, IMPORT_BYTES);
    if (text === null) return json(413, { ok: false, error: "too_large" });
    try {
      body = JSON.parse(text);
    } catch {
      return json(400, { ok: false, error: "bad_json" });
    }
    if (!body || typeof body !== "object" || Array.isArray(body)) return json(400, { ok: false, error: "bad_export" });
  }
  try {
    return passthrough(await internal(`/internal/me/${path}`, { method: "POST", user, client: clientKey(request), body }));
  } catch {
    return unavailable();
  }
}
