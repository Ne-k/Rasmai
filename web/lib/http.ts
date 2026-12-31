import { NextResponse } from "next/server";
import { env } from "./env";

/** The visitor's address, for per-client limits.

 * Behind Cloudflare (MAIMAI_BEHIND_CLOUDFLARE) it states the address outright in CF-Connecting-IP.
 * Behind anything else that header is whatever the client chose to send, so it is ignored unless the
 * flag says Cloudflare is the only way in. Failing that, the *last* hop of X-Forwarded-For is the one
 * the proxy in front of us appended; the first hop is client-chosen too, and keying a limiter on
 * either would let one client pick a fresh key per request. */
export function clientKeyFromHeaders(headers: Headers): string {
  if (env.behindCloudflare()) {
    const cloudflare = (headers.get("cf-connecting-ip") ?? "").trim();
    if (cloudflare) return cloudflare;
  }
  const forwarded = (headers.get("x-forwarded-for") ?? "").split(",").map((hop) => hop.trim()).filter(Boolean);
  if (forwarded.length) return forwarded[forwarded.length - 1];
  return (headers.get("x-real-ip") ?? "").trim() || "local";
}

export function clientKey(request: Request): string {
  return clientKeyFromHeaders(request.headers);
}

/** True when Anubis had this visitor solve its challenge. It writes this header itself on every request it passes on, so nobody
 *  can send their own. Without Anubis in front, as in development, there is no check to pass. */
export function passedCheck(request: Request): boolean {
  return !env.behindAnubis() || request.headers.get("x-anubis-status") === "PASS";
}

/** True when a POST came from our own pages.

 * Browsers state the relationship outright in Sec-Fetch-Site, which is the reliable signal:
 * Firefox sends `Origin: null` on same-origin posts under a strict referrer policy, so the
 * Origin header alone would refuse honest sign-ins. Origin is the fallback for old browsers. */
export function sameOrigin(request: Request): boolean {
  const site = request.headers.get("sec-fetch-site");
  if (site) return site === "same-origin" || site === "none";
  const origin = request.headers.get("origin");
  if (!origin || origin === "null") return false;
  try {
    const given = new URL(origin).host;
    const host = request.headers.get("host") ?? "";
    return given === new URL(env.publicUrl()).host || given === host;
  } catch {
    return false;
  }
}

export function json(status: number, body: unknown): NextResponse {
  return NextResponse.json(body, { status, headers: { "Cache-Control": "no-store" } });
}

export function redirect(location: string): NextResponse {
  return new NextResponse(null, { status: 303, headers: { Location: location, "Cache-Control": "no-store" } });
}

/** The body as text, or null once it passes `limit` bytes. Counted as it arrives: Content-Length is the sender's word, and a chunked body has none. */
export async function readText(request: Request, limit: number): Promise<string | null> {
  if (Number(request.headers.get("content-length") ?? "0") > limit) return null;
  if (!request.body) return "";
  const reader = request.body.getReader();
  const chunks: Uint8Array[] = [];
  let size = 0;
  for (;;) {
    const { done, value } = await reader.read();
    if (done) break;
    size += value.byteLength;
    if (size > limit) {
      await reader.cancel().catch(() => {});
      return null;
    }
    chunks.push(value);
  }
  return new TextDecoder().decode(Buffer.concat(chunks));
}

/** JSON or form body as a flat string map; bodies over 64 KB are refused, and so is JSON that is not an object. */
export async function parseBody(request: Request): Promise<Record<string, string>> {
  const type = request.headers.get("content-type") ?? "";
  const raw = await readText(request, 65536);
  if (raw === null) throw new Error("request body too large");
  if (type.includes("application/json")) {
    const parsed = JSON.parse(raw || "{}") as Record<string, unknown>;
    if (!parsed || typeof parsed !== "object" || Array.isArray(parsed)) throw new Error("request body is not an object");
    return Object.fromEntries(Object.entries(parsed).map(([key, value]) => [key, String(value ?? "")]));
  }
  return Object.fromEntries(new URLSearchParams(raw).entries());
}

export function wantsHtml(request: Request): boolean {
  return (request.headers.get("accept") ?? "").includes("text/html");
}
