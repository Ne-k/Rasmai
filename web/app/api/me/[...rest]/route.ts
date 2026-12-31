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
  // a whole song is never handed out: Wrapped gets its short clips sealed, by POST
  if (!path || path === "track") return json(404, { ok: false, error: "not_found" });
  try {
    return passthrough(await internal(`/internal/me/${path}`, { user, query: new URL(request.url).searchParams }));
  } catch {
    return unavailable();
  }
}

/** What can be posted, and the most bytes each may carry: 0 for the ones that take no body. An app is a few short fields and
 *  its picture is up to 256 KB as base64, so anything bigger is not from the page. */
const WRITES: Record<string, number> = {
  refresh: 0,
  "kamaitachi/unfollow": 0,
  "admin/delete-feedback": 65536,
  "admin/update": 65536,
  "admin/control": 8192,
  unlink: 8192,
  sharing: 65536,
  settings: 65536,
  favorites: 65536,
  "favorites/change": 8192,
  friends: 8192,
  server: 1024,
  "wrapped/song": 1024,
  beta: 65536,
  "beta/feedback": 65536,
  "kamaitachi/sources": 8192,
  apps: 8192,
  "apps/update": 8192,
  "apps/secret": 8192,
  "apps/review": 8192,
  "apps/delete": 8192,
  "apps/icon": 400_000,
  import: IMPORT_BYTES,
};

/** The dashboard's writes. The bot refuses the admin ones to everyone else the same way it refuses the developer page
 *  itself, so nothing here has to know who is allowed. */
export async function POST(request: Request, { params }: Params) {
  if (!apiLimiter.allow(clientKey(request))) return json(429, { ok: false, error: "rate_limited" });
  if (!sameOrigin(request)) return json(403, { ok: false, error: "cross_origin" });
  const user = currentUser(request);
  if (!user) return json(401, { ok: false, error: "signed_out" });
  const path = tail((await params).rest);
  if (!path || !Object.hasOwn(WRITES, path)) return json(404, { ok: false, error: "not_found" });
  let body: unknown = {};
  if (WRITES[path]) {
    const text = await readText(request, WRITES[path]);
    if (text === null) return json(413, { ok: false, error: "too_large" });
    try {
      body = JSON.parse(text);
    } catch {
      return json(400, { ok: false, error: "bad_json" });
    }
    // the bot reads every one of these as a set of named fields
    if (!body || typeof body !== "object" || Array.isArray(body)) return json(400, { ok: false, error: path === "import" ? "bad_export" : "bad_json" });
  }
  try {
    return passthrough(await internal(`/internal/me/${path}`, { method: "POST", user, client: clientKey(request), body }));
  } catch {
    return unavailable();
  }
}
