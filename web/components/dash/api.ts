import { createContext } from "react";
import { activeT } from "@/lib/i18n/active";

export type DiscordUser = { id: string; name: string; handle: string; avatar: string };

export type HistoryPoint = {
  recordedAt: string;
  rating: number;
  best50: number;
  newTotal: number;
  oldTotal: number;
  charts: number;
  plays: number;
};

export type RefreshStatus = {
  running: boolean;
  stage?: string;
  done?: number;
  total?: number;
  detail?: string;
  error?: string;
  finishedAt?: string;
};

/** Where the favorites feature stands: `added` counts the songs Rasmai added, `stale` is an agreement to older wording (so off),
 *  and `termsVersion` is the wording in force, sent back with a yes. */
export type Favorites = { on: boolean; agreedAt: string; added: number; stale: boolean; termsVersion: string };

/** What one press of a favorites button came back with: the ticked songs as DX NET showed them just then, which the page shows and never stores. */
export type FavoritesAnswer = {
  message: string;
  page: { title: string; rasmai: boolean }[];
  count: number;
  limit: number;
  lost?: string[];
};

/** A friend on maimai DX NET, by the number DX NET gives them. */
export type Friend = { idx: string; name: string; rating: number; favorite: boolean };

/** A friend's score on one chart; `mine` is null where the player has none, and `constant` 0 for a chart the database lacks. */
export type FriendScore = {
  title: string;
  chart_type: string;
  difficulty: string;
  level: string;
  constant: number;
  cover: string;
  theirs: number;
  mine: number | null;
  rank: string;
  rating: number;
  fc: string;
  fs: string;
};

/** One player's score on a chart, beside their friends'. */
export type FriendStanding = { name: string; favorite: boolean; you: boolean; score: number; rank: string; fc: string; fs: string };

/** Friends' scores on one chart: `without` names the friends read who have none, and `read` of the `friends` were asked about so far. */
export type ChartFriends = { rows: FriendStanding[]; without: string[]; read: number; friends: number };

export type Sharing = {
  on: boolean;
  url: string;
  sections: { best50: boolean; traits: boolean; recent: boolean; areas: boolean };
  // what the link turns into when it is pasted in Discord
  card: { on: boolean; chart: boolean; gain: boolean; charts: boolean; plays: boolean };
  embed: { region: boolean; charts: boolean };
  // counted in the anonymous statistics behind a chart's clear rate; absent means yes
  cohort?: boolean;
  colour: string;
  colours: string[];
  visual: string;
  visuals: { key: string; needs: string; ready: boolean }[];
};

export type TraitFamily = {
  key: string;
  label: string;
  note: string;
  offset: number;
  charts: number;
  traits: number;
  plays: number;
  verified: boolean;
  inside: Trait[];
};

export type BetaVerdict = "better" | "same" | "worse";

type BetaSaid = { verdict: BetaVerdict; said: string; saidAt: string };

export type BetaFeature = {
  key: string;
  label: string;
  note: string;
  said?: BetaSaid | null;   // what this person already said about it, if anything
  ready?: boolean;
  status?: string;
  done?: number;
  total?: number;
  read?: number;
  waiting?: number;
  percent?: number;
  eta?: number;      // seconds left at the pace the charts are being read
};

export type Beta = { on: Record<string, boolean>; features: BetaFeature[] };

/** A server's name is free text written by third parties. */
export type Source = { server: string; official: boolean; charts: number; fixed: boolean };
/** The best score on each chart from one source; `playedAt` is "" where Kamaitachi has no time for it, `official` the best official score elsewhere. */
export type SourceCharts = {
  total: number;
  charts: { title: string; type: string; difficulty: string; level: string; cover: string; achievement: number; fc: string; playedAt: string; official: number | null }[];
};

/** The overview of one private server, laid over the account's own; its fields are the bot's `server_payload`. */
export type ServerView = Pick<Overview, "profile" | "snapshot" | "history" | "analysis" | "playHistory" | "wrapped" | "judgements" | "sinceLast" | "settings"> & {
  server: string;
  live: boolean;
  relink: boolean;
  readable: boolean;
  stale: boolean;
  readAt: string;
};

/** The private server the dashboard shows, "" for the official scores. */
export const Viewing = createContext("");

/** An address under /api/me/ asked about the server on show. */
export function forServer(path: string, server: string): string {
  return server ? `${path}${path.includes("?") ? "&" : "?"}server=${encodeURIComponent(server)}` : path;
}

export type Overview = {
  user: DiscordUser;
  linked: boolean;
  providers: string[];
  oauth: boolean;
  google?: boolean;
  region?: string;
  /** The two links an account can have at once: a maimai DX NET sign-in, and a Kamaitachi profile it follows. */
  maimai?: boolean;
  kamaitachi?: string;
  /** Whether the profile was linked through Kamaitachi's own sign-in, rather than followed by its name alone. */
  kamaitachiKeyed?: boolean;
  /** Each server Kamaitachi hands over scores from, most charts first. */
  sources?: Source[];
  /** The private servers the dashboard can be switched to, and the one shown first for a player with no official score. */
  servers?: string[];
  home?: string;
  /** The private servers linked here with a sign-in of their own, working or not. */
  linkedServers?: string[];
  /** Whether a map of the areas was ever read for the account. */
  hasAreas?: boolean;
  profile?: { name: string; rating: number; dan: string; title: string; totalPlayCount: number; updatedAt: string; nameplate?: string };
  snapshot?: { recordedAt: string; best50: number; newTotal: number; oldTotal: number; charts: number };
  history?: HistoryPoint[];
  settings?: Record<string, string | boolean | number>;
  refresh?: RefreshStatus;
  sessionExpired?: string;
  sessionDeletesAt?: string;
  admin?: boolean;
  sharing?: Sharing;
  favorites?: Favorites;
  beta?: Beta;
  playHistory?: number;
  /** The year Wrapped shows, or 0 outside December and January. */
  wrapped?: number;
  judgements?: JudgementProfileData | null;
  sinceLast?: { since: string; ratingDelta: number; plays: number; newBests: number } | null;
  analysis?: {
    profile?: {
      comfortConstant: number;
      curve?: { c: number; e: number; s: number }[];
      reachConstant: number;
      hardestS: number;
      playedCeiling?: number;
      sampleSize?: number;
      habits?: {
        age?: { plays: number; medianYears: number; freshShare: number; newestQuarterYears: number };
        rerates?: { charts: number; rating: number };
        notes?: { notes: number; charts: number };
        warmUp?: { firstTrack: number; laterTracks: number; gap: number; plays: number; p: number; colder: boolean };
      };
      traits?: Trait[];
      traitAxes?: Trait[];
      traitFamilies?: TraitFamily[];
      [key: string]: unknown;
    };
    traitPractice?: TraitPractice[];
    best50?: {
      total: number;
      newTotal: number;
      oldTotal: number;
      newCutoff: number;
      oldCutoff: number;
      newSlotsOpen: number;
      oldSlotsOpen: number;
    };
    reachableGain?: number;
  };
};

export type JudgementProfileData = {
  plays: number;
  types: { kind: string; notes: number; share: number; lossShare: number; stakeShare?: number;
           per100: number; clean: number; tilt: number }[];
  weak: string | null;
  bonus?: number;          // the slice of the 1% only a critical break earns
  bonusPerPlay?: number;
  bonusShare?: number;
  fast: number;
  late: number;
  lateShare: number | null;
  lostPerPlay: number;
};

export type ChartRow = {
  title: string;
  type: string;
  difficulty: string;
  level: string;
  constant: number;
  accuracy: number;
  rank: string;
  rating: number;
  fc: string;
  fs: string;
  dx: number;
  maxDx: number;
  new: boolean;
  plays: number;
  cover: string;
  genre: string;
  artist: string;
  inBest50: boolean;
  estimated?: boolean;
  recent?: boolean;
};

type Recommendation = {
  song: string;
  difficulty: number;
  current_accuracy: number;
  target_accuracy: number;
  current_rating: number;
  target_rating: number;
  potential_gain: number;
  current_rank: string;
  target_rank: string;
  level: string;
  cover_url: string;
  chart_type: string;
  difficulty_type: string;
  category: string;
  plays: number;
  expected: number;
  estimated?: boolean;
  feasibility: number;
  is_new: boolean;
  is_unplayed?: boolean;
  value_chart_reason?: string;
  required_accuracy: number;
};

type PlanStep = {
  option: {
    title: string;
    chart_type: string;
    difficulty_type: string;
    level: string;
    constant: number;
    cover: string;
    is_new: boolean;
    is_unplayed: boolean;
    current_accuracy: number;
    current_rank: string;
    target_accuracy: number;
    target_rank: string;
    target_rating: number;
    feasibility: number;
    plays: number;
  };
  gain: number;
  cumulative: number;
};

export type NewPick = {
  title: string;
  chart_type: string;
  difficulty: string;
  level: string;
  constant: number;
  genre: string;
  cover: string;
  is_new: boolean;
  expected_accuracy: number;
  expected_rank: string;
  expected_rating: number;
  rating_gain: number;
  odds_of_s: number;
};

export type Picks = {
  challenge: string;
  label: string;
  level?: string;
  scope?: string;
  recommendations: Recommendation[];
  summary: { reachableGain?: number; ratingMoves?: number; fallbackFrom?: string; [key: string]: unknown } | null;
  plan: {
    goal: number;
    start: number;
    needed: number;
    total: number;
    reached: boolean;
    shortfall: number;
    averageStretch: number;
    fallbackFrom: string | null;
    steps: PlanStep[];
  };
  newCharts: NewPick[];
  newWindow: [number, number];
};

export type PlayDetail = {
  fast: number;
  late: number;
  combo: number;
  max_combo: number;
  sync: number;
  max_sync: number;
  achievement: number;
  notes: Record<string, { critical: number; perfect: number; great: number; good: number; miss: number }>;
  lost: Record<string, number>;
};

export type RecentPlay = {
  position: number;
  idx?: string;
  title: string;
  difficulty: string;
  chart_type: string;
  level: string;
  constant?: number;
  achievement: number | null;
  rank: string;
  dx: number;
  max_dx: number;
  fc: string;
  fs: string;
  track: number | string;
  time: string;
  day: string;
  chart_rating: number;
  pb: boolean;
  in_b50: boolean;
  cover: string;
};

export type AreaEntry = {
  name: string;
  kind: "area" | "event";
  distance: number;
  state: "not_started" | "in_progress" | "completed" | "ended";
  stateLabel: string;
  toGo: number | null;
  milestone: number | null;
  playsToGo: number | null;
  pace: number | null;
  ownPace: boolean;
  image: string;
  imageKey: string;
  english: string;
  chinese: string;
  version: string;
  addedAsia: string;
  rewards: AreaReward[];
  nextReward: (AreaReward & { toGo: number }) | null;
  firstGift: AreaReward | null;
  nextRewards: AreaReward[];
  periodStart: string | null;
  periodEnd: string | null;
  since: string | null;
  gained: number;
};

export type AreaReward = { total: number; kind: string; name: string; reached: boolean; playsToGo: number | null };

export type AreaSummary = {
  areas: AreaEntry[];
  events: AreaEntry[];
  ended: AreaEntry[];
  pace: number | null;
  readings: number;
  readAt: string | null;
  counts: { travelling: number; completed: number; untouched: number; ended: number };
};

export type LookupTarget = { title: string; cover?: string; type?: string; difficulty?: string };

type PatternTag = { tag: string; label: string; english: string; charts: number; community: boolean; dimension: string };
type PatternChart = {
  title: string;
  chart_type: string;
  difficulty: string;
  level: string;
  constant: number;
  cover: string;
  played: boolean;
  accuracy: number | null;
  rank: string;
  rating: number;
  note: string;
  tags: string[];
};
export type PatternBrowse = { tags: PatternTag[]; tag: string; english: string; level: string; difficulty: string; charts: PatternChart[] };

export type UnlockArea = { line: number; name: string; title: string; distance: number; state: string; milestone: number | null };

export type SearchHit = {
  title: string;
  alias: string;
  artist: string;
  genre: string;
  cover: string;
  charters: string[];
  charts: { chart_type: string; difficulty: string; level: string; constant: number; played: boolean; accuracy: number | null; rank: string }[];
};

type LadderStep = { rank: string; need: number; rating: number; gain: number; odds: number };

/** How often the people who play a chart reach an SS, beside how often players of their rating do on charts of its level. */
export type Observed = { rate: number; expected: number; players: number; lean: "harder" | "easier" | "same" };

export type ChartDetail = {
  title: string;
  chart_type: string;
  difficulty: string;
  level: string;
  constant: number;
  notes: number;
  version: number;
  intl: boolean;
  regions?: string[];   // cabinets that have it: jp, intl, cn
  deleted: boolean;
  designer: string;
  is_new: boolean;
  played: boolean;
  note: string;
  accuracy?: number;
  rank?: string;
  rating?: number;
  fc?: string;
  fs?: string;
  dx?: number;
  max_dx?: number;
  stars?: number;
  plays?: number;
  usual: number | null;
  prediction: { expected: number; sigma: number; rank: string; low: number; high: number; new_best: number | null; plays: number; tier_offset: number; tier: string } | null;
  ladder: LadderStep[];
  history: { when: string; achievement: number; dx: number; fc: string; fs: string; source: string; constant: number; rating: number }[];
  video: string | null;
  youtube: string;
  noteSplit: Record<string, number> | null;
  released: string;
  patterns: ChartPattern[];
  observed?: Observed | null;   // only when enough players have played it
  viewer?: boolean;             // the server holds the chart, so the page can play it
};

type ChartPattern = { key: string; label: string; dimension: string; community: boolean; offset: number | null };

export type Trait = { dimension: string; label: string; english?: string; offset: number; count: number; plays?: number; verified?: boolean; leaning?: boolean; p?: number; read?: boolean };
type PracticeChart = { title: string; chart_type: string; difficulty: string; level: string;
                              constant: number; cover: string; accuracy: number | null;
                              stale?: boolean };   // the score is old, not what they do now
export type TraitPractice = { label: string; english: string; tag: string; verified: boolean; offset: number; count: number; charts: PracticeChart[] };

export type SongLookup = {
  title: string;
  alias: string;
  artist: string;
  genre: string;
  cover: string;
  bpm: string;
  reading: string;
  version: string;
  selected: number;
  charts: ChartDetail[];
};

/** The codes the site's API answers with, as sentences a person can act on, in the page's language, with the bot's error id
 *  when it gave one, for the person to quote when they ask for help. */
function describeError(status: number, body: Record<string, unknown>): string {
  const said = sentenceFor(status, body);
  const id = typeof body.errorId === "string" && /^[0-9A-F]{8}$/.test(body.errorId) ? body.errorId : "";
  return id ? `${said} ${activeT("dash.api")("errorId", { id })}` : said;
}

function sentenceFor(status: number, body: Record<string, unknown>): string {
  const t = activeT("dash.api");
  const known = ["bot_unreachable", "rate_limited", "signed_out", "bad_response", "not_linked"] as const;
  const code = String(body.error ?? "");
  const hit = known.find((k) => k === code);
  if (hit) return t(hit);
  if (typeof body.message === "string" && body.message) return body.message;
  if (status === 502 || status === 503 || status === 504) return t("bot_unreachable");
  if (status === 429) return t("rate_limited");
  if (status === 401) return t("signed_out");
  if (status === 404) return t("notFound");
  if (status >= 500) return t("server");
  if (status === 0) return t("network");
  return code ? code.replace(/_/g, " ") : t("generic", { status });
}

export class ApiError extends Error {
  status: number;
  body: Record<string, unknown>;
  code: string;
  constructor(status: number, body: Record<string, unknown>) {
    super(describeError(status, body));
    this.status = status;
    this.body = body;
    this.code = String(body.error ?? "");
  }
}

export const SIGNED_OUT_EVENT = "rasmai:signed-out";

/** Where this person's analysis stands in the bot's build queue, or null once it is built. */
export const QUEUE_EVENT = "rasmai:queue";
export type QueueSpot = { position: number; eta: number } | null;

function announceQueue(spot: QueueSpot) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(QUEUE_EVENT, { detail: spot }));
}

/** A 401 from any call means the session is gone; the dashboard listens for this and shows the sign-in gate. */
function announceSignedOut(body: Record<string, unknown>) {
  if (typeof window !== "undefined") window.dispatchEvent(new CustomEvent(SIGNED_OUT_EVENT, { detail: body }));
}

async function fetchJSON<T>(path: string, init: RequestInit): Promise<T> {
  let r: Response;
  try {
    r = await fetch(path, { credentials: "same-origin", ...init, headers: { Accept: "application/json", ...(init.headers ?? {}) } });
  } catch {
    throw new ApiError(0, { error: "network" });
  }
  if (r.status === 204) return {} as T;
  let body: Record<string, unknown> | null = null;
  try {
    body = (await r.json()) as Record<string, unknown>;
  } catch {
    body = null;
  }
  if (r.status === 401) announceSignedOut(body ?? {});
  if (!r.ok) throw new ApiError(r.status, body ?? {});
  if (body === null) throw new ApiError(r.status, { error: "bad_response" });
  return body as T;
}

/** A GET, asked again while the bot says the analysis behind it is still queued, telling the page its place in line meanwhile. */
export async function getJSON<T>(path: string): Promise<T> {
  let queued = false;
  for (let tries = 0; ; tries++) {
    try {
      const answer = await fetchJSON<T>(path, {});
      if (queued) announceQueue(null);
      return answer;
    } catch (e) {
      const building = e instanceof ApiError && e.status === 503 && e.code === "building";
      if (!building || tries >= 120) {
        if (queued) announceQueue(null);
        throw e;
      }
      queued = true;
      announceQueue({ position: Number(e.body.position) || 1, eta: Number(e.body.eta) || 0 });
      await new Promise((resolve) => setTimeout(resolve, (Number(e.body.retryAfter) || 3) * 1000));
    }
  }
}

export async function postJSON<T>(path: string, body?: unknown): Promise<T> {
  return fetchJSON<T>(path, body === undefined ? { method: "POST" } : { method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body) });
}
