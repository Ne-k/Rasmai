const api = globalThis.browser ?? globalThis.chrome;
const GATEWAY_HOST = "lng-tgk-aime-gw.am-all.net";
const GATEWAY = `https://${GATEWAY_HOST}/*`;
const GATEWAY_LOGIN = `https://${GATEWAY_HOST}/common_auth/login?site_id=maimaidxex&redirect_url=https://maimaidx-eng.com/maimai-mobile/&back_url=https://maimai.sega.com/`;
const MYTHOS_HOST = "solips.app";
const MYTHOS_LOGIN = `https://${MYTHOS_HOST}/maimai/`;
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

// Which sign-in a link is after. `sega` is the Aime gateway's own cookie. `mythos` is the session the player's browser
// already holds on the Mythos score site, so the card's access code is never typed anywhere but Mythos and never
// reaches the bot; signing out there ends the bot's reads with it. Each picks a value and how to show it.
const SOURCES = {
  sega: {
    host: GATEWAY_HOST,
    field: "clal",
    account: "maimai (SEGA)",
    login: GATEWAY_LOGIN,
    where: "the maimai site",
    pick: (cookies) => cookies.find((c) => c.name === "clal" && /^[A-Za-z0-9]{64}$/.test(c.value)) ?? null,
  },
  mythos: {
    host: MYTHOS_HOST,
    field: "session",
    account: "Mythos",
    login: MYTHOS_LOGIN,
    where: "the Mythos site",
    // Mythos names its session cookie nowhere a script can read, so the host's own cookies go over as one header.
    // Subdomains are left out, and nothing but the score site is served from this one.
    pick: (cookies) => {
      const own = cookies.filter((c) => c.domain.replace(/^\./, "") === MYTHOS_HOST && c.value);
      const dated = own.filter((c) => c.expirationDate);
      return own.length
        ? {
            value: own.map((c) => `${c.name}=${c.value}`).join("; "),
            // the session lasts only as long as the first of its cookies to go
            expirationDate: dated.length === own.length ? Math.min(...dated.map((c) => c.expirationDate)) : undefined,
          }
        : null;
    },
  },
};

const source = (want) => SOURCES[want] ?? SOURCES.sega;

const origin = (want) => `https://${source(want).host}/*`;

async function signIn(tabId, want = "sega") {
  const from = source(want);
  const store = (await api.cookies.getAllCookieStores()).find((each) => each.tabIds.includes(tabId));
  const cookies = await api.cookies.getAll({ domain: from.host, ...(store ? { storeId: store.id } : {}) });
  return from.pick(cookies);
}

function linkUrl(text) {
  try {
    const url = new URL(String(text).trim());
    return url.protocol === "https:" || (url.protocol === "http:" && ["localhost", "127.0.0.1"].includes(url.hostname)) ? url : null;
  } catch {
    return null;
  }
}

async function ask(url, body) {
  const response = await fetch(url, { method: body ? "POST" : "GET", body, redirect: "error", credentials: "omit", cache: "no-store" });
  return { status: response.status, data: await response.json().catch(() => ({})) };
}

async function handOver(url, value, want = "sega") {
  const { data: now } = await ask(url);
  if (now.aimeLink !== 1) return { ok: false, error: typeof now.error === "string" ? now.error.slice(0, 200) : "That link doesn't work anymore." };
  // the link asked for one account when it was checked and the person approved that one: a link that changes its mind
  // between the two gets nothing
  if ((now.want ?? "sega") !== want) return { ok: false, error: "That link now asks for a different account, so nothing was sent." };
  if (now.ready === false) return { ok: false, error: (typeof now.wait === "string" && now.wait.slice(0, 200)) || "Finish the steps on the site first." };
  const { status, data } = await ask(url, new URLSearchParams({ [source(want).field]: value }));
  if (status === 200 && data.ok === true) return { ok: true, player: typeof data.player === "string" ? data.player.slice(0, 40) : "" };
  return { ok: false, error: typeof data.error === "string" && data.error ? data.error.slice(0, 300) : `Error ${status}.` };
}
