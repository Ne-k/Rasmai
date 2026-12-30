const api = globalThis.browser ?? globalThis.chrome;

document.documentElement.setAttribute("data-aime-helper", api.runtime.getManifest().version);
document.dispatchEvent(new Event("aime-helper"));

// only a real press counts: a script on the page can't make one
let opened = 0;
let seen = false;
document.addEventListener("click", async (event) => {
  const button = event.target instanceof Element ? event.target.closest("[data-aime-oauth]") : null;
  if (!button || !event.isTrusted || button.hasAttribute("data-aime-busy") || Date.now() - opened < 3000) return;
  button.setAttribute("data-aime-busy", "");
  let answer = null;
  // on a page left open while the extension updated, the call itself throws
  try {
    answer = await api.runtime.sendMessage({ type: "oauth", ticket: button.getAttribute("data-aime-ticket"), unseen: opened > 0 && !seen });
  } catch {}
  button.removeAttribute("data-aime-busy");
  if (!answer?.ok) return void button.dispatchEvent(new Event("aime-failed", { bubbles: true }));
  opened = Date.now();
  button.setAttribute("data-aime-opened", "");
  button.dispatchEvent(new Event("aime-opened", { bubbles: true }));
}, true);

api.runtime.onMessage.addListener((message, sender, respond) => {
  if (message?.type !== "ticket") return;
  seen = true;
  respond(document.querySelector("[data-aime-oauth]")?.getAttribute("data-aime-ticket") ?? "");
});
