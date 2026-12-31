import { clientKey, json, passedCheck } from "@/lib/http";
import { internal, passthrough, unavailable } from "@/lib/internal";
import { apiLimiter } from "@/lib/limiter";

/** What the connect page needs. The gateway link is only for someone who passed the human check. */
export async function GET(request: Request) {
  if (!apiLimiter.allow(clientKey(request))) return json(429, { ok: false, kind: "rate_limited" });
  if (!passedCheck(request)) return json(403, { ok: false, kind: "verify" });
  const query = new URL(request.url).searchParams;
  try {
    return passthrough(await internal("/internal/connect-info", { query }));
  } catch {
    return unavailable();
  }
}
