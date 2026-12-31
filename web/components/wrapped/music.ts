import type { Song } from "./screens";

export type Music = { play: (song: Song | null) => void; pause: () => void; resume: () => void; mute: (on: boolean) => void; close: () => void };

const CROSSFADE = 0.7;

// crypto.subtle is missing on a page served over plain http, where no clip could be opened
export const musicAvailable = () => typeof window !== "undefined" && typeof window.AudioContext === "function" && Boolean(window.crypto?.subtle);

/** One of the reader's own clips. Each is sealed for a key made here for this one ask, so what the network shows is not a song. */
async function clip(song: Song, year: number, server: string): Promise<ArrayBuffer> {
  const curve = { name: "ECDH", namedCurve: "P-256" };
  const mine = await crypto.subtle.generateKey(curve, false, ["deriveKey"]);
  const key = btoa(String.fromCharCode(...new Uint8Array(await crypto.subtle.exportKey("raw", mine.publicKey))));
  const answer = await fetch("/api/me/wrapped/song", {
    method: "POST", credentials: "same-origin", headers: { "Content-Type": "application/json" }, body: JSON.stringify({ song, year, server, key }),
  });
  if (!answer.ok) throw new Error(String(answer.status));
  const sent = await answer.arrayBuffer();
  const theirs = await crypto.subtle.importKey("raw", sent.slice(0, 65), curve, false, []);
  const shared = await crypto.subtle.deriveKey({ name: "ECDH", public: theirs }, mine.privateKey, { name: "AES-GCM", length: 256 }, false, ["decrypt"]);
  return crypto.subtle.decrypt({ name: "AES-GCM", iv: sent.slice(65, 77) }, shared, sent.slice(77));
}

/** Starts the music. Call it from a press: a browser only lets sound begin there. Null where it cannot start, and the story goes on without. */
export function startMusic(songs: Song[], year: number, server: string): Music | null {
  let ctx: AudioContext;
  try {
    ctx = new AudioContext({ latencyHint: "playback" });
  } catch {
    return null;
  }
  const master = ctx.createGain();
  master.gain.value = 0;
  master.connect(ctx.destination);
  // all of them at once, so a screen's song is there when the screen is
  const ready = new Map(songs.map((song) => [song, clip(song, year, server).then((bytes) => ctx.decodeAudioData(bytes))]));
  ready.forEach((loading) => loading.catch(() => undefined));
  let wanted: Song | null = null;
  let now: { song: Song; source: AudioBufferSourceNode; gain: GainNode } | null = null;
  let paused = false;
  let muted = false;
  let rest = 0;
  const sync = () => {
    window.clearTimeout(rest);
    master.gain.cancelScheduledValues(ctx.currentTime);
    const silent = paused || muted;
    master.gain.setTargetAtTime(silent ? 0 : 0.8, ctx.currentTime, 0.06);
    // silence is faded to, and then the clock itself is stopped, so the song waits where it was
    if (silent) rest = window.setTimeout(() => void ctx.suspend(), 320);
    else void ctx.resume();
  };
  sync();
  return {
    play: (song) => {
      if (!song || song === wanted) return;
      wanted = song;
      ready.get(song)?.then((buffer) => {
        // another screen may have asked for its own while this one was on its way
        if (wanted !== song || now?.song === song || ctx.state === "closed") return;
        const t = ctx.currentTime;
        now?.gain.gain.setTargetAtTime(0, t, CROSSFADE / 4);
        now?.source.stop(t + CROSSFADE * 2);
        const source = new AudioBufferSourceNode(ctx, { buffer, loop: true });
        const gain = new GainNode(ctx, { gain: 0 });
        gain.gain.setTargetAtTime(1, t, CROSSFADE / 4);
        source.connect(gain).connect(master);
        source.start(t);
        now = { song, source, gain };
      }).catch(() => undefined);       // a clip that did not come leaves the one before it playing
    },
    pause: () => { paused = true; sync(); },
    resume: () => { paused = false; sync(); },
    mute: (on) => { muted = on; sync(); },
    close: () => {
      window.clearTimeout(rest);
      void ctx.close();
    },
  };
}
