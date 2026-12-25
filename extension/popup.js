const button = document.getElementById("go");
const copyButton = document.getElementById("copy");
const said = document.getElementById("said");
const lead = document.getElementById("lead");
const dest = document.getElementById("dest");
const card = document.getElementById("card");
const goes = document.getElementById("goes");
const spin = document.getElementById("spin");
const who = document.getElementById("who");
const forWho = document.getElementById("for");
let tab = null;
const linkField = document.getElementById("link");
let way = "copy";
// which account the link in the box is after; only an /api/link check ever moves it off the gateway's
let want = "sega";
let link = null;
let typing;
let busy = false;
let lastRead = "";
let known = "";
let sure = false;

function showWho(name) {
  known = name;
  sure = false;
  who.textContent = name ? `✓ ${name}` : "not a verified bot";
  who.className = name ? "ok" : "no";
}

function say(text, bad = false, href = "") {
  said.textContent = text;
  said.className = bad ? "bad" : "";
  if (href) {
    const a = document.createElement("a");
    a.href = href;
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = "Sign in";
    said.append(" ", a);
  }
}

function showCard(state, cookie) {
  const from = source(want);
  card.dataset.state = state;
  document.getElementById("kind").textContent = want === "mythos" ? "Mythos sign-in" : "Aime sign-in";
  document.getElementById("badge").textContent = { found: "signed in", none: "not signed in", sent: "sent", unknown: "not checked" }[state];
  const until = document.getElementById("until");
  until.textContent = "";
  if (state === "none") {
    const a = document.createElement("a");
    a.href = from.login;
    a.target = "_blank";
    a.rel = "noopener";
    a.textContent = `Sign in on ${from.where}`;
    until.append(a);
  } else if (cookie?.expirationDate) {
    until.textContent = `Expires ${new Date(cookie.expirationDate * 1000).toLocaleString(undefined, { dateStyle: "medium", timeStyle: "short" })}`;
  }
}

async function peek() {
  try {
    if (!(await api.permissions.contains({ origins: [origin(want)] }))) return;
    const [active] = await api.tabs.query({ active: true, currentWindow: true });
    const cookie = await signIn(active?.id);
    showCard(cookie ? "found" : "none", cookie);
  } catch {

  }
}

function onPage(value) {
  const form = document.querySelector("form[data-aime-link]");
  const field = document.querySelector('input[name="clal"], [data-aime-cookie]');
  if (!value) return { way: form ? "post" : field ? "fill" : "copy", grant: document.querySelector("[data-aime-grant]")?.getAttribute("data-aime-grant") || "" };
  if (form) {
    const action = new URL(form.getAttribute("action") || location.href, location.href);
    if (action.origin !== location.origin || (action.protocol !== "https:" && !["localhost", "127.0.0.1"].includes(action.hostname))) return { error: "the form sends to another site, so it was blocked" };
    const body = new URLSearchParams(new FormData(form));
    body.set(form.dataset.aimeLink || "token", value);
    return fetch(action, { method: (form.getAttribute("method") || "post").toUpperCase(), body, credentials: "same-origin", headers: { Accept: "text/html" } })
      .then((response) => {
        if (response.redirected) location.href = response.url;
        return { posted: true, status: response.status, redirected: response.redirected };
      })
      .catch((error) => ({ error: String(error) }));
  }
  if (!field) return { error: "the box on this page is gone" };
  // React only notices a value set through the native setter
  Object.getOwnPropertyDescriptor(HTMLInputElement.prototype, "value").set.call(field, value);
  field.dispatchEvent(new Event("input", { bubbles: true }));
  field.focus();
  return { filled: true };
}

async function inPage(value) {
  const [result] = await api.scripting.executeScript({ target: { tabId: tab.id }, func: onPage, args: [value] });
  return result ? result.result : undefined;
}

async function look() {
  // the in-page ways stay on the gateway: any site can put a form on its page, but only a checked /api/link
  // whose grant Rasmai signed is ever told a Mythos session
  want = "sega";
  [tab] = await api.tabs.query({ active: true, currentWindow: true });
  const { host, origin, protocol, hostname } = new URL(tab?.url || "about:blank");
  let found = null;
  try {
    found = tab?.id && (protocol === "https:" || (protocol === "http:" && ["localhost", "127.0.0.1"].includes(hostname))) ? await inPage("") : null;
  } catch {
    found = null;
  }
  way = found?.way || "copy";
  showWho(way === "copy" ? "" : await bot(found.grant, origin));
  forWho.textContent = "";
  lead.textContent = "";
  delete button.dataset.done;
  dest.textContent = way === "copy" ? "" : host;
  goes.hidden = way === "copy";
  button.textContent = way === "post" ? "Link my account" : way === "fill" ? "Fill it in" : "Copy sign-in";
  button.disabled = false;
  copyButton.hidden = way === "copy";
}

async function readLink() {
  lastRead = linkField.value.trim();
  link = null;
  if (want !== "sega") {
    // before anything shows the Copy button again, which must never act on a Mythos session
    want = "sega";
    showCard("unknown");
  }
  say("");
  if (!linkField.value.trim()) return look();
  const url = linkUrl(linkField.value);
  button.disabled = true;
  button.textContent = "Send";
  delete button.dataset.done;
  copyButton.hidden = false;
  goes.hidden = !url;
  dest.textContent = url ? url.host : "";
  showWho("");
  who.textContent = "";
  forWho.textContent = "";
  if (!url) {
    lead.textContent = "Not a link. It has to start with https://";
    return;
  }
  lead.textContent = "Checking…";
  try {
    const { data } = await ask(url);
    if (url.href !== linkUrl(linkField.value)?.href) return;
    if (data.aimeLink !== 1) {
      lead.textContent = typeof data.error === "string" ? data.error.slice(0, 200) : "This site doesn't take sign-ins from the extension.";
      return;
    }
    showWho(await bot(data.grant, url.origin));
    if (url.href !== linkUrl(linkField.value)?.href) return;
    // a Mythos session is every cookie of its site, so unlike the gateway's one value it never goes to a site nobody vouches for
    if (data.want === "mythos" && !known) {
      lead.textContent = "Only a verified bot can ask for your Mythos sign-in.";
      return;
    }
    // only past the last check on the box, so a link the person replaced mid-check cannot leave its account behind
    want = data.want === "mythos" ? "mythos" : "sega";
    link = { url };
    forWho.textContent = known && typeof data.for === "string" && data.for ? `For ${data.for.slice(0, 48)}` : "";
    lead.textContent = want === "mythos" ? "Sends only your Mythos sign-in." : "";
    button.textContent = want === "mythos" ? "Link Mythos" : "Send";
    // a Mythos session is a whole Cookie header: there is nowhere to paste it, so it is not put on the clipboard
    copyButton.hidden = want === "mythos";
    showCard("unknown");
    button.disabled = false;
  } catch {
    lead.textContent = "Couldn't reach it.";
  }
}

async function sendToLink(link, value) {
  const done = await handOver(link.url, value, want);
  if (!done.ok) return say(done.error, true);
  say(`Linked${done.player ? ` as ${done.player}` : ""}.`);
  linkField.value = "";
  lastRead = "";
  return true;
}

async function signedIn() {
  const from = source(want);
  // Firefox: permissions.request has to be the first await of a click. Mythos is asked for only here, and only for a
  // link that asked for it, so nobody who never links Mythos is made to grant it.
  if (!(await api.permissions.request({ origins: [origin(want)] }))) {
    say(`It needs permission to read your ${from.account} sign-in.`, true);
    return null;
  }
  const cookie = await signIn(tab?.id, want);
  showCard(cookie ? "found" : "none", cookie);
  if (!cookie) say(`Not signed in on ${from.where}.`, true, from.login);
  return cookie ?? null;
}

async function toClipboard(cookie) {
  await navigator.clipboard.writeText(cookie.value);
  say("Copied.");
}

async function copy() {
  if (busy) return;
  busy = true;
  copyButton.disabled = true;
  try {
    const cookie = await signedIn();
    if (cookie) await toClipboard(cookie);
  } catch (error) {
    say(`Didn't work: ${error && error.message ? error.message : error}`, true);
  } finally {
    busy = false;
    copyButton.disabled = false;
  }
}

function sending(on) {
  spin.hidden = !on;
  if (on) {
    button.textContent = "Sending…";
    button.setAttribute("aria-busy", "true");
  } else {
    button.removeAttribute("aria-busy");
  }
}

function finished(text) {
  button.dataset.done = "";
  button.textContent = text;
}

async function go() {
  clearTimeout(typing);
  if (linkField.value.trim() !== lastRead) return readLink();
  if (busy) return;
  if ((link || way !== "copy") && !known && !sure) {
    sure = true;
    button.textContent = "Send anyway";
    say("Not a verified bot. Only send if you trust this site.", true);
    return;
  }
  busy = true;
  const target = link;
  const how = way;
  const label = button.textContent;
  button.disabled = true;
  linkField.disabled = true;
  try {
    const cookie = await signedIn();
    if (!cookie) return;
    if (target) {
      sending(true);
      if (await sendToLink(target, cookie.value)) {
        link = null;
        showCard("sent", cookie);
        finished("Linked ✓");
      }
      return;
    }
    if (how === "copy") {
      await toClipboard(cookie);
      return;
    }
    if (how === "post") sending(true);
    const result = await inPage(cookie.value);
    if (!result || result.error) {
      say(`Didn't work: ${result?.error ?? "the page didn't respond"}`, true);
    } else if (result.filled) {
      say("Filled in.");
      showCard("sent", cookie);
    } else if (result.redirected) {
      say("Sent.");
      showCard("sent", cookie);
      finished("Sent ✓");
    } else {
      say(result.status < 400 ? "Sent." : `Error ${result.status}.`, result.status >= 400);
    }
  } catch (error) {
    say(`Didn't work: ${error && error.message ? error.message : error}`, true);
  } finally {
    busy = false;
    sending(false);
    linkField.disabled = false;
    if (!("done" in button.dataset)) {
      button.textContent = label;
      button.disabled = false;
    }
  }
}

button.addEventListener("click", go);
copyButton.addEventListener("click", copy);
linkField.addEventListener("input", () => {
  clearTimeout(typing);
  typing = setTimeout(readLink, 400);
});
look();
peek();
