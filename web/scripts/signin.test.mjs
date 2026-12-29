import assert from "node:assert/strict";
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
const { newFlow, readFlow, withFlow } = await import("../lib/signin.ts");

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
