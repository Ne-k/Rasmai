export type WrappedChart = { title: string; type: string; difficulty: string; level: string; constant: number; cover: string };

/** What /api/me/wrapped answers. With `enough` false only year, years, soFar and plays mean anything. */
export type WrappedData = {
  year: number;
  years: number[];
  soFar: boolean;
  enough: boolean;
  player: string;
  plays: number;
  days: number;
  months: number[];
  busiestMonth: number | null;
  busiestDay: { date: string; plays: number } | null;
  charts: number;
  firstTime: number;
  newBests: number;
  fullCombos: number;
  allPerfects: number;
  rating: { from: number; to: number; change: number; points: { at: string; rating: number }[] } | null;
  top: { chart: WrappedChart; plays: number }[];
  best: { chart: WrappedChart; achievement: number; rank: string; rating: number; fc: string; fs: string; at: string }[];
  jump: { chart: WrappedChart; from: number; to: number; at: string } | null;
  level: { name: string; plays: number } | null;
  style: "explorer" | "regular" | "climber" | "collector" | null;
  /** Which song each part of the year plays, where Rasmai has a clip: two parts that are one song name the same. */
  songs?: Songs;
};

export type Song = "second" | "top" | "best" | "jump";
export type Songs = Partial<Record<Song, Song>>;

export type ScreenId = "open" | "plays" | "months" | "level" | "top" | "five" | "best" | "jump" | "rating" | "style" | "share";

/** The screens a year has something to say on, in the order they play. */
export function screensFor(d: WrappedData): ScreenId[] {
  const has: Record<ScreenId, boolean> = {
    open: true,
    plays: d.plays > 0,
    months: Boolean(d.busiestMonth) && (d.months ?? []).some((n) => n > 0),
    level: Boolean(d.level?.name) && (d.level?.plays ?? 0) > 0,
    top: (d.top?.[0]?.plays ?? 0) > 0,
    // a list of one would only repeat the screen before it
    five: (d.top?.length ?? 0) > 1,
    best: Boolean(d.best?.length),
    jump: Boolean(d.jump) && d.jump!.to > d.jump!.from,
    rating: Boolean(d.rating),
    style: Boolean(d.style),
    share: true,
  };
  return (Object.keys(has) as ScreenId[]).filter((id) => has[id]);
}

/** The song a screen plays: its own chart's, the second most played under the opening numbers, and the most played at the end and
 *  wherever a song has no clip. */
export function songFor(id: ScreenId, songs: Songs = {}): Song | null {
  const own: Song = id === "best" || id === "jump" ? id : ["open", "plays", "months", "level"].includes(id) ? "second" : "top";
  return songs[own] ?? songs.top ?? Object.values(songs)[0] ?? null;
}

/** How many of the ring's eight buttons a share lights: none for nothing, all eight only for everything. */
export function lit(part: number, whole: number): number {
  if (!(part > 0) || !(whole > 0)) return 0;
  if (part >= whole) return 8;
  return Math.min(7, Math.max(1, Math.round((8 * part) / whole)));
}

/** The share of a year that its play style rests on, as the two numbers the style screen names. */
export function styleShare(d: WrappedData): [number, number] {
  if (d.style === "climber") return [d.newBests, d.plays];
  if (d.style === "collector") return [d.fullCombos + d.allPerfects, d.charts];
  if (d.style === "explorer") return [d.firstTime, d.charts];
  return [d.charts - d.firstTime, d.charts];
}
