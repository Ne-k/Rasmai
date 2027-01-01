import assert from "node:assert/strict";
import test from "node:test";

const { lit, screensFor, songFor, styleShare } = await import("../components/wrapped/screens.ts");

const { ml_kem768 } = await import("@noble/post-quantum/ml-kem.js");
const { startMusic } = await import("../components/wrapped/music.ts");

const chart = { title: "Made Up", type: "dx", difficulty: "master", level: "13+", constant: 13.7, cover: "" };
const full = {
  year: 2026, years: [2026], soFar: false, enough: true, player: "TESTER", plays: 412, days: 63,
  months: [0, 0, 20, 31, 40, 52, 61, 80, 44, 38, 26, 20], busiestMonth: 8, busiestDay: { date: "2026-08-14", plays: 24 },
  charts: 180, firstTime: 95, newBests: 140, fullCombos: 22, allPerfects: 3,
  rating: { from: 14210, to: 14822, change: 612, points: [{ at: "2026-01-04T20:11:00", rating: 14210 }, { at: "2026-12-20T20:11:00", rating: 14822 }] },
  top: [{ chart, plays: 31 }, { chart, plays: 20 }],
  best: [{ chart, achievement: 100.6021, rank: "SSS+", rating: 315, fc: "FC+", fs: "", at: "2026-08-14T12:00:00" }],
  jump: { chart, from: 92.1, to: 100.2, at: "2026-08-14T12:00:00" },
  level: { name: "13+", plays: 120 },
  style: "explorer",
};

test("a full year plays every screen in order, and a screen with nothing to say is left out", () => {
  assert.deepEqual(screensFor(full), ["open", "plays", "months", "level", "top", "five", "best", "jump", "rating", "style", "share"]);
  const thin = { ...full, busiestMonth: null, level: null, top: [full.top[0]], best: [], jump: null, rating: null, style: null };
  assert.deepEqual(screensFor(thin), ["open", "plays", "top", "share"]);
  assert.deepEqual(screensFor({ ...thin, top: [] }), ["open", "plays", "share"]);
  // a score that did not rise is no jump, and a level nobody played is no level
  assert.ok(!screensFor({ ...full, jump: { ...full.jump, to: 92.1 } }).includes("jump"));
  assert.ok(!screensFor({ ...full, level: { name: "13+", plays: 0 } }).includes("level"));
  // a rating that fell still has its screen
  assert.ok(screensFor({ ...full, rating: { ...full.rating, to: 14000, change: -210 } }).includes("rating"));
});

test("the ring lights none of its buttons for nothing and all eight only for everything", () => {
  assert.deepEqual([lit(0, 10), lit(1, 1000), lit(5, 10), lit(999, 1000), lit(10, 10), lit(3, 0)], [0, 1, 4, 7, 8, 0]);
  assert.deepEqual(styleShare(full), [95, 180]);
  assert.deepEqual(styleShare({ ...full, style: "climber" }), [140, 412]);
  assert.deepEqual(styleShare({ ...full, style: "collector" }), [25, 180]);
  assert.deepEqual(styleShare({ ...full, style: "regular" }), [85, 180]);
});

test("each screen plays its own song, one with no clip falls back to the most played, and no clips means no music", () => {
  const all = { top: "top", second: "second", best: "best", jump: "jump" };
  assert.deepEqual(screensFor(full).map((id) => songFor(id, all)), ["second", "second", "second", "second", "top", "top", "best", "jump", "top", "top", "top"]);
  assert.deepEqual([songFor("open", { top: "top" }), songFor("best", { top: "top" }), songFor("top", { jump: "jump" })], ["top", "top", "jump"]);
  assert.deepEqual([songFor("top", {}), songFor("top")], [null, null]);
  // the best run and the biggest jump on one song: it plays on
  assert.equal(songFor("jump", { ...all, jump: "best" }), "best");
});

test("the page opens a clip as the bot seals it: the sealed key (1088 bytes), the nonce (12), then the AES-GCM text", async () => {
  const song = new TextEncoder().encode("a clip");
  const kept = [globalThis.window, globalThis.AudioContext, globalThis.fetch];
  try {
    globalThis.window = globalThis;
    globalThis.fetch = async (_url, { body }) => {
      const { cipherText, sharedSecret } = ml_kem768.encapsulate(new Uint8Array(Buffer.from(JSON.parse(body).key, "base64")));
      const nonce = crypto.getRandomValues(new Uint8Array(12));
      const key = await crypto.subtle.importKey("raw", sharedSecret, "AES-GCM", false, ["encrypt"]);
      return new Response(Buffer.concat([cipherText, nonce, new Uint8Array(await crypto.subtle.encrypt({ name: "AES-GCM", iv: nonce }, key, song))]));
    };
    const opened = await new Promise((resolve, reject) => {
      const gain = { value: 0, cancelScheduledValues() {}, setTargetAtTime() {} };
      globalThis.AudioContext = class {
        currentTime = 0;
        createGain() { return { gain, connect() {} }; }
        resume() {}
        decodeAudioData(bytes) { resolve(new Uint8Array(bytes)); return new Promise(() => {}); }
      };
      setTimeout(() => reject(new Error("the clip was never opened")), 5000).unref();
      startMusic(["top"], 2026, "");
    });
    assert.deepEqual(opened, song);
  } finally {
    [globalThis.window, globalThis.AudioContext, globalThis.fetch] = kept;
  }
});
