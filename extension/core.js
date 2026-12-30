const api = globalThis.browser ?? globalThis.chrome;
const GATEWAY_HOST = "lng-tgk-aime-gw.am-all.net";
const GATEWAY_LOGIN = `https://${GATEWAY_HOST}/common_auth/login?site_id=maimaidxex&redirect_url=https://maimaidx-eng.com/maimai-mobile/&back_url=https://maimai.sega.com/`;
// what a request can ask for, by its scope, and the field it is sent in
const SIGN_INS = new Map([
  ["maimai:clal", { site: "maimai", host: GATEWAY_HOST, origin: `https://${GATEWAY_HOST}/*`, cookie: "clal", shape: /^[A-Za-z0-9]{64}$/, field: "clal", login: GATEWAY_LOGIN }],
  ["missless:session", { site: "Missless", host: "missless.net", origin: "*://missless.net/*", cookie: "UserSession", shape: /^s(%3A|:)[\w.%+/-]{60,290}$/i, field: "session", login: "https://missless.net/home" }],
]);
// rasmai.lol's grant keys, current then next
const GRANT_KEYS = ["M0LrAExCamq5MP8PG5FzLsnpNxV-CYz1EB_Jw98jT2A"];
const HOME = "https://rasmai.lol";

const bytes = (text) => Uint8Array.from(atob(text.replace(/-/g, "+").replace(/_/g, "/")), (c) => c.charCodeAt(0));

async function signedBy(prefix, note) {
  const [body, signature] = String(note ?? "").split(".");
  const signed = new TextEncoder().encode(prefix + body);
  for (const key of GRANT_KEYS) {
    try {
      const held = await crypto.subtle.importKey("raw", bytes(key), "Ed25519", false, ["verify"]);
      if (await crypto.subtle.verify("Ed25519", held, bytes(signature), signed)) return JSON.parse(new TextDecoder().decode(bytes(body)));
    } catch {
      continue;
    }
  }
  return null;
}

async function bot(grant, origin) {
  const grants = await signedBy("aime-grant.", grant);
  return grants?.v === 1 && grants.origin === origin && grants.exp * 1000 > Date.now() && typeof grants.name === "string" ? grants.name.slice(0, 40) : "";
}

async function signIn(tabId, { host, cookie, shape } = SIGN_INS.get("maimai:clal")) {
  const store = (await api.cookies.getAllCookieStores()).find((each) => each.tabIds.includes(tabId));
  const cookies = await api.cookies.getAll({ domain: host, name: cookie, ...(store ? { storeId: store.id } : {}) });
  return cookies.find((c) => shape.test(c.value));
}

async function ask(url, body) {
  const response = await fetch(url, { method: body ? "POST" : "GET", body, redirect: "error", credentials: "omit", cache: "no-store" });
  return { status: response.status, data: await response.json().catch(() => ({})) };
}
