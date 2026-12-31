import assert from "node:assert/strict";
import { readFileSync, readdirSync } from "node:fs";
import { registerHooks } from "node:module";
import test from "node:test";

// Next resolves "./env" and "next/server" with no extension; node on its own does not
registerHooks({
  resolve(specifier, context, next) {
    if (specifier === "next/server") return next("next/server.js", context);
    return next(specifier.startsWith("./") && context.parentURL.includes("/web/lib/") ? `${specifier}.ts` : specifier, context);
  },
});
process.env.RASMAI_SESSION_SECRET = "a secret for the test alone";

const { NextResponse } = await import("next/server");
const { SESSION_COOKIE, currentUser, sign, verify } = await import("../lib/session.ts");
const { passedCheck } = await import("../lib/http.ts");
const { newFlow, readFlow, startSignIn, withFlow } = await import("../lib/signin.ts");

const now = () => Date.now() / 1000;
const asking = (cookie) => new Request("https://rasmai.lol/me/", { headers: { cookie } });

test("a session is read back until it runs out, and never once it is altered or signed with another key", () => {
  const user = { id: "100000000000000042", name: "Tester", handle: "tester", avatar: "" };
  const good = sign({ ...user, exp: now() + 60 });
  assert.equal(currentUser(asking(`${SESSION_COOKIE}=${good}`))?.id, user.id);
  assert.equal(currentUser(asking("")), null);
  assert.equal(verify(sign({ ...user, exp: now() - 1 })), null);
  assert.equal(verify(sign(user)), null, "a token with no end date was taken");

  const [body, mac] = good.split(".");
  const other = Buffer.from(JSON.stringify({ ...user, id: "100000000000000099", exp: now() + 60 })).toString("base64url");
  for (const forged of [`${other}.${mac}`, `${body}.`, body, `${body}.${mac.slice(2)}`, "."]) assert.equal(verify(forged), null, forged);

  process.env.RASMAI_SESSION_SECRET = "another secret";
  assert.equal(verify(good), null);
  process.env.RASMAI_SESSION_SECRET = "a secret for the test alone";
});

test("a sign-in is finished only by the browser, the provider and the state that started it", () => {
  const flow = newFlow("google", "", false);
  const cookie = withFlow(new NextResponse(), flow).headers.get("set-cookie").split(";")[0];
  assert.deepEqual(readFlow(asking(cookie), "google", flow.state), flow);
  assert.equal(readFlow(asking(cookie), "google", newFlow("google", "", false).state), null);
  assert.equal(readFlow(asking(cookie), "google", ""), null);
  assert.equal(readFlow(asking(cookie), "discord", flow.state), null);
  assert.equal(readFlow(asking(""), "google", flow.state), null);
});

test("behind Anubis, only a request that passed its check gets through, and Anubis challenges every path that asks for one", async () => {
  const asked = (status) => new Request("https://rasmai.lol/auth/discord", { headers: status ? { "x-anubis-status": status } : {} });
  assert.equal(passedCheck(asked("")), true, "with no Anubis in front there is no check");
  process.env.MAIMAI_BEHIND_ANUBIS = "true";
  assert.equal(passedCheck(asked("PASS")), true);
  for (const status of ["", "CHALLENGE", "pass"]) assert.equal(passedCheck(asked(status)), false, status);
  const refused = startSignIn(asked(""), "discord", true, () => "https://discord.com/");
  assert.equal(refused.headers.get("location"), "/me/?error=verify");
  assert.equal(startSignIn(asked("PASS"), "discord", true, () => "https://discord.com/").headers.get("location"), "https://discord.com/");
  delete process.env.MAIMAI_BEHIND_ANUBIS;

  const rule = new RegExp(/name: human-check\s+path_regex: (\S+)/.exec(readFileSync(new URL("../../anubis.yaml", import.meta.url), "utf8"))[1]);
  const app = new URL("../app/", import.meta.url);
  const guarded = readdirSync(app, { recursive: true })
    .map((file) => file.replaceAll("\\", "/"))
    .filter((file) => file.endsWith("route.ts") && /passedCheck\(|startSignIn\(/.test(readFileSync(new URL(file, app), "utf8")))
    .map((file) => `/${file.replace("/route.ts", "")}`);
  assert.equal(guarded.length, 6, guarded.join(" "));
  for (const path of [...guarded, "/connect", "/feedback"]) assert.ok(rule.test(path) && rule.test(`${path}/`), path);
  for (const path of ["/", "/me/", "/connected/", "/auth/callback", "/auth/google/callback/", "/api/health", "/api/oauth/approve", "/oauth/token", "/p/abc/card.png", "/sitemap.xml"]) assert.ok(!rule.test(path), path);
});

test("every form and body-less call on the site goes to a route that takes it, and no sign-in is posted", () => {
  const web = new URL("../", import.meta.url);
  const read = (path) => readFileSync(new URL(path, web), "utf8");
  const pages = ["app/", "components/"].flatMap((dir) =>
    readdirSync(new URL(dir, web), { recursive: true }).map((file) => dir + file.replaceAll("\\", "/")).filter((file) => file.endsWith(".tsx")));
  const writes = read("app/api/me/[...rest]/route.ts");
  let forms = 0;
  let calls = 0;
  for (const page of pages) {
    const text = read(page);
    for (const [, action] of text.matchAll(/<form (?=[^>]*method="post")[^>]*action="([^"]+)"/g)) {
      if (page.includes("developers/docs")) continue; // a sample for other apps
      forms += 1;
      assert.match(read(`app${action}/route.ts`), /export (async function|const) POST\b/, `${page} posts to ${action}`);
    }
    assert.doesNotMatch(text, /method="post"[^>]*action=\{`\/auth/, `${page} posts a sign-in, which only takes GET`);
    for (const [, path] of text.matchAll(/postJSON(?:<[^>]*>)?\("\/api\/me\/([^"]+)"\)/g)) {
      calls += 1;
      assert.match(writes, new RegExp(`^\\s*"?${path}"?: 0,`, "m"), `${page} sends ${path} no body, and the route wants one`);
    }
  }
  assert.ok(forms >= 2 && calls >= 1, `${forms} forms, ${calls} calls`);
});
