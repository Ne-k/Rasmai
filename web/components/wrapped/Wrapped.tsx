"use client";

import { useCallback, useEffect, useMemo, useRef, useState, type CSSProperties, type PointerEvent, type ReactNode } from "react";
import { useTranslations } from "next-intl";
import { activeTag } from "@/lib/i18n/active";
import { ApiError, QUEUE_EVENT, forServer, getJSON, type QueueSpot } from "@/components/dash/api";
import { ErrorText, num, pct } from "@/components/dash/bits";
import { RatingPlate } from "@/components/dash/RatingPlate";
import { musicAvailable, startMusic, type Music } from "./music";
import { lit, screensFor, songFor, styleShare, type ScreenId, type WrappedChart, type WrappedData } from "./screens";

type T = ReturnType<typeof useTranslations<"wrapped">>;
type Picture = File | "busy" | "failed";

const TIERS: Record<string, string> = { basic: "BASIC", advanced: "ADVANCED", expert: "EXPERT", master: "MASTER", remaster: "Re:MASTER", utage: "UTAGE" };
const tier = (chart: WrappedChart) => (TIERS[chart.difficulty?.toLowerCase()] ? chart.difficulty.toLowerCase() : "master");
const tierColour = (chart: WrappedChart) => ({ "--tier": `var(--d-${tier(chart)})` }) as CSSProperties;

// the colour a screen floods with: the game's own for a chart, one of Rasmai's three for a number
const FIELD: Record<ScreenId, string> = {
  open: "night", plays: "pink", months: "night", level: "cyan", top: "tier", five: "night", best: "tier", jump: "gold", rating: "night", style: "", share: "night",
};
const STYLE_FIELD = { explorer: "cyan", climber: "gold", collector: "pink", regular: "tier" };
const SOUND_KEY = "rasmai-wrapped-sound";
const SECONDS: Partial<Record<ScreenId, number>> = { top: 7.5, five: 9, best: 8, style: 8 };

const month = (index: number, width: "long" | "narrow") => new Date(2000, index, 1).toLocaleDateString(activeTag(), { month: width });
// a bare date is read as local noon, so no time zone moves it onto the day before
const date = (iso: string) => new Date(iso.length === 10 ? `${iso}T12:00:00` : iso).toLocaleDateString(activeTag(), { day: "numeric", month: "long" });

const ICONS = {
  close: "M6 6l12 12M18 6L6 18",
  pause: "M9 5v14M15 5v14",
  play: "M8 5l11 7-11 7z",
  previous: "M15 5l-7 7 7 7",
  next: "M9 5l7 7-7 7",
  sound: "M4 9.5v5h3.5L12 18V6L7.5 9.5zM15.5 9a4.2 4.2 0 010 6M18 6.5a7.8 7.8 0 010 11",
  silent: "M4 9.5v5h3.5L12 18V6L7.5 9.5zM16 9.5l5 5M21 9.5l-5 5",
};
function Icon({ name }: { name: keyof typeof ICONS }) {
  return <svg viewBox="0 0 24 24" aria-hidden="true"><path d={ICONS[name]} /></svg>;
}

/** The cabinet from the front: its round screen and eight buttons, `on` of them lit clockwise from the top right. */
function Cabinet({ on = 0, chase = false, children }: { on?: number; chase?: boolean; children?: ReactNode }) {
  return (
    <div className={chase ? "w-cab chase" : "w-cab"}>
      <svg viewBox="0 0 200 200">
        <circle className="glass" cx="100" cy="100" r="62" />
        <circle className="rim" cx="100" cy="100" r="80" />
        {Array.from({ length: 8 }, (_, i) => {
          const angle = ((-67.5 + i * 45) * Math.PI) / 180;
          const at = { cx: (100 + 80 * Math.cos(angle)).toFixed(1), cy: (100 + 80 * Math.sin(angle)).toFixed(1) };
          return (
            <g key={i}>
              <circle className="btn" {...at} r="9" />
              {i < on ? <circle className="btn lit" {...at} r="9" style={{ "--i": i } as CSSProperties} /> : null}
            </g>
          );
        })}
      </svg>
      {children ? <div className="w-cab-in">{children}</div> : null}
    </div>
  );
}

/** A figure whose characters rise into place one after another; a screen reader gets it whole. */
function Roll({ text }: { text: string }) {
  return (
    <>
      <span className="vh">{text}</span>
      <span className="w-roll" aria-hidden="true">
        {[...text].map((c, i) => <b key={i} style={{ "--i": i } as CSSProperties}>{c}</b>)}
      </span>
    </>
  );
}

/** A jacket in its difficulty's frame; one that cannot be had leaves the cabinet in its place. */
function Cover({ chart }: { chart: WrappedChart }) {
  const [lost, setLost] = useState(false);
  const file = (chart.cover || "").split("/").pop()?.split("?")[0] ?? "";
  return (
    <span className="w-cover" style={tierColour(chart)}>
      {file && !lost ? <img src={`/api/jacket/${encodeURIComponent(file)}`} alt="" draggable={false} onError={() => setLost(true)} /> : <Cabinet />}
    </span>
  );
}

function Meta({ chart, children }: { chart: WrappedChart; children?: ReactNode }) {
  const kind = chart.type?.toLowerCase() === "dx" ? "DX" : chart.type?.toLowerCase() === "std" ? "STD" : "";
  return (
    <p className="w-meta" style={tierColour(chart)}>
      <b>{TIERS[tier(chart)]}</b> {chart.level}{kind ? ` · ${kind}` : ""}{children}
    </p>
  );
}

function Screen({ id, d, t, home, picture, onRetry, onReplay, begin, quiet }: {
  id: ScreenId; d: WrappedData; t: T; home: string; picture: Picture; onRetry: () => void; onReplay: () => void;
  begin: ((music: boolean) => void) | null; quiet: boolean;
}) {
  if (id === "open") {
    return (
      <>
        <div className="w-art a-open" aria-hidden="true"><Cabinet on={8} /></div>
        <div className="w-text">
          <h1 id="w-lead" className="w-big"><Roll text={String(d.year)} /></h1>
          <p className="w-sub">{t(d.soFar ? "open.lineSoFar" : "open.line", { player: d.player })}</p>
          {begin ? (
            // the choice last made, or the silent one for someone who asked for less motion, comes first; nothing sounds until one is pressed
            <div className="w-actions">
              {(quiet ? [false, true] : [true, false]).map((on, i) => (
                <button key={String(on)} type="button" className={i ? "w-btn" : "w-btn main"} onClick={() => begin(on)}>{t(on ? "open.music" : "open.silent")}</button>
              ))}
            </div>
          ) : null}
          <p className="w-note">{t(begin ? "open.hintMusic" : "open.hint")}</p>
        </div>
      </>
    );
  }
  if (id === "plays") {
    return (
      <>
        <div className="w-art a-plays" aria-hidden="true"><i /><i /><i /></div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("plays.lead")}</h1>
          <p className="w-big" style={{ "--n": num(d.plays).length } as CSSProperties}><Roll text={num(d.plays)} /></p>
          <p className="w-sub">{t("plays.days", { plays: d.plays, days: d.days, charts: d.charts })}</p>
          <p className="w-note">{t("plays.note")}</p>
        </div>
      </>
    );
  }
  if (id === "months") {
    const most = Math.max(...d.months, 1);
    const busiest = d.busiestMonth! - 1;
    return (
      <>
        <ol className="w-art a-months">
          {d.months.map((n, i) => (
            <li key={i} className={i === busiest ? "top" : undefined} style={{ "--h": n / most, "--i": i } as CSSProperties}>
              <span className="vh">{t("months.row", { month: month(i, "long"), plays: n })}</span>
              <span className="track" aria-hidden="true"><i /></span>
              <b aria-hidden="true">{month(i, "narrow")}</b>
            </li>
          ))}
        </ol>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("months.lead")}</h1>
          <p className="w-big w-word">{month(busiest, "long")}</p>
          <p className="w-sub">{t("months.plays", { plays: d.months[busiest] })}</p>
          {d.busiestDay ? <p className="w-note">{t("months.day", { date: date(d.busiestDay.date), plays: d.busiestDay.plays })}</p> : null}
        </div>
      </>
    );
  }
  if (id === "level") {
    const level = d.level!;
    return (
      <>
        <div className="w-art a-level" aria-hidden="true" style={{ "--n": level.name.length } as CSSProperties}><b>{level.name}</b></div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("level.lead")}</h1>
          <p className="vh">{level.name}</p>
          <p className="w-sub">{t("level.share", { plays: level.plays, total: d.plays })}</p>
          <div className="w-share" aria-hidden="true"><i style={{ "--p": Math.min(1, level.plays / d.plays) } as CSSProperties} /></div>
        </div>
      </>
    );
  }
  if (id === "top") {
    const { chart, plays } = d.top[0];
    return (
      <>
        <div className="w-art a-cover" aria-hidden="true"><Cover chart={chart} /></div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("top.lead")}</h1>
          <p className="w-title">{chart.title}</p>
          <Meta chart={chart} />
          <p className="w-sub w-count">{t("top.plays", { plays })}</p>
        </div>
      </>
    );
  }
  if (id === "five") {
    return (
      <>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("five.lead")}</h1>
        </div>
        <ol className="w-five">
          {d.top.map(({ chart, plays }, i) => (
            <li key={i} style={{ "--i": d.top.length - 1 - i } as CSSProperties}>
              <b className="w-rank" aria-hidden="true">{i + 1}</b>
              <Cover chart={chart} />
              <span className="w-row">
                <span className="w-row-title">{chart.title}</span>
                <Meta chart={chart}> · <span className="w-plays">{t("five.plays", { plays })}</span></Meta>
              </span>
            </li>
          ))}
        </ol>
      </>
    );
  }
  if (id === "best") {
    const b = d.best[0];
    return (
      <>
        <div className="w-art a-cover" aria-hidden="true"><Cover chart={b.chart} /></div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("best.lead")}</h1>
          <p className="w-big w-pct"><Roll text={pct(b.achievement, 4)} /></p>
          <p className="w-marks">{[b.rank, b.fc, b.fs].filter((m) => m && m !== "NONE").map((m) => <b key={m}>{m}</b>)}</p>
          <p className="w-title small">{b.chart.title}</p>
          <Meta chart={b.chart} />
          <p className="w-note">{t("best.rating", { rating: b.rating, date: date(b.at.slice(0, 10)) })}</p>
        </div>
      </>
    );
  }
  if (id === "jump") {
    const j = d.jump!;
    return (
      <>
        <div className="w-art a-jump" aria-hidden="true">
          <div className="w-climb">
            <span className="to">{pct(j.to, 4)}</span>
            <span className="from">{pct(j.from, 4)}</span>
            <div className="hold"><i /></div>
          </div>
        </div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("jump.lead")}</h1>
          <p className="w-big w-pct"><Roll text={`+${pct(j.to - j.from, 4)}`} /></p>
          <p className="w-sub">{t("jump.span", { from: pct(j.from, 4), to: pct(j.to, 4) })}</p>
          <div className="w-chart">
            <Cover chart={j.chart} />
            <div>
              <p className="w-title small">{j.chart.title}</p>
              <Meta chart={j.chart}> · {date(j.at.slice(0, 10))}</Meta>
            </div>
          </div>
        </div>
      </>
    );
  }
  if (id === "rating") {
    const r = d.rating!;
    // each read where it was read: a line spaced by time, not by how often the scores were fetched
    const points = r.points.map((p) => ({ at: Date.parse(p.at), on: p.at, rating: p.rating })).filter((p) => p.at && p.rating > 0).sort((a, b) => a.at - b.at);
    const values = points.map((p) => p.rating);
    const low = Math.min(...values);
    const span = Math.max(Math.max(...values) - low, 10);
    const start = points[0]?.at ?? 0;
    const length = Math.max((points[points.length - 1]?.at ?? 0) - start, 1);
    const y = (v: number) => 92 - ((v - low) / span) * 84;
    const x = (at: number) => ((at - start) * 100) / length;
    return (
      <>
        <div className="w-art a-rating" aria-hidden="true">
          {points.length > 1 ? (
            <div className="w-line">
              <svg viewBox="0 0 100 100" preserveAspectRatio="none">
                <path d={points.map((p, i) => `${i ? "L" : "M"}${x(p.at).toFixed(2)} ${y(p.rating).toFixed(2)}`).join(" ")} vectorEffect="non-scaling-stroke" />
              </svg>
              <i className="veil" />
              <b style={{ top: `${y(values[values.length - 1])}%` }} />
              <span className="first">{date(points[0].on)}</span>
              <span className="last">{date(points[points.length - 1].on)}</span>
            </div>
          ) : null}
        </div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("rating.lead")}</h1>
          <p className="w-big w-plate"><RatingPlate rating={r.to} /></p>
          <p className="w-sub">{t("rating.line", { dir: r.change > 0 ? "up" : r.change < 0 ? "down" : "same", change: num(Math.abs(r.change)), from: num(r.from) })}</p>
        </div>
      </>
    );
  }
  if (id === "style") {
    const [part, whole] = styleShare(d);
    return (
      <>
        <div className="w-art a-style" aria-hidden="true">
          <Cabinet on={lit(part, whole)}><b>{num(part)}</b><span>/ {num(whole)}</span></Cabinet>
        </div>
        <div className="w-text">
          <h1 id="w-lead" className="w-lead">{t("style.lead")}</h1>
          <p className="w-big w-word">{t(`style.${d.style!}.name`)}</p>
          <p className="w-sub">{t(`style.${d.style!}.line`, { plays: d.plays, charts: d.charts, part, whole })}</p>
          <p className="w-note w-sums">{t.rich("style.sums", { firstTime: d.firstTime, newBests: d.newBests, fullCombos: d.fullCombos, allPerfects: d.allPerfects, b: (c) => <b>{c}</b> })}</p>
        </div>
      </>
    );
  }
  const top = d.top[0];
  const shareable = picture instanceof File && typeof navigator.canShare === "function" && navigator.canShare({ files: [picture] });
  const save = (file: File) => {
    const href = URL.createObjectURL(file);
    const link = document.createElement("a");
    link.href = href;
    link.download = file.name;
    document.body.appendChild(link);
    link.click();
    link.remove();
    // the browser needs the address to outlive the click, not the call
    setTimeout(() => URL.revokeObjectURL(href), 10_000);
  };
  return (
    <>
      <div className="w-card">
        <p className="w-card-head">
          <span className="w-mark">Ras<span>mai</span></span>
          <b>{d.year}</b>
        </p>
        <h1 id="w-lead" className="w-card-name">{d.player}</h1>
        <p className="w-card-sums">{t.rich(d.soFar ? "share.sumsSoFar" : "share.sums", { plays: d.plays, days: d.days, charts: d.charts, b: (c) => <b>{c}</b> })}</p>
        {top ? (
          <div className="w-chart">
            <Cover chart={top.chart} />
            <div>
              <p className="w-row-title">{top.chart.title}</p>
              <Meta chart={top.chart}> · <span className="w-plays">{t("five.plays", { plays: top.plays })}</span></Meta>
            </div>
          </div>
        ) : null}
        {d.rating || d.style ? (
          <p className="w-card-foot">
            {d.rating ? <RatingPlate rating={d.rating.to} /> : null}
            {d.style ? <b>{t(`style.${d.style}.name`)}</b> : null}
          </p>
        ) : null}
      </div>
      <div className="w-text">
        <div className="w-actions">
          {picture === "failed" ? (
            <button type="button" className="w-btn main" onClick={onRetry}>{t("share.retry")}</button>
          ) : (
            <button type="button" className="w-btn main" disabled={!(picture instanceof File)} onClick={() => picture instanceof File && save(picture)}>
              {t(picture === "busy" ? "share.drawing" : "share.save")}
            </button>
          )}
          {shareable ? (
            // a share sheet the person closes is not a failure
            <button type="button" className="w-btn" onClick={() => navigator.share({ files: [picture] }).catch(() => undefined)}>{t("share.share")}</button>
          ) : null}
          <button type="button" className="w-btn" onClick={onReplay}>{t("share.replay")}</button>
          <a className="w-btn" href={home}>{t("share.back")}</a>
        </div>
        <p className="w-note" role="status">{picture === "failed" ? t("share.failed") : ""}</p>
      </div>
    </>
  );
}

function Story({ d, server, home }: { d: WrappedData; server: string; home: string }) {
  const t = useTranslations("wrapped");
  const ids = useMemo(() => screensFor(d), [d]);
  const [at, setAt] = useState(0);
  const [paused, setPaused] = useState(false);
  const [held, setHeld] = useState(false);
  const [hidden, setHidden] = useState(false);
  const id = ids[at];
  const last = at === ids.length - 1;
  const go = useCallback((by: number) => setAt((i) => Math.min(ids.length - 1, Math.max(0, i + by))), [ids.length]);

  useEffect(() => {
    const seen = () => setHidden(document.hidden);
    document.addEventListener("visibilitychange", seen);
    return () => document.removeEventListener("visibilitychange", seen);
  }, []);

  // sound is the reader's choice at the opening and from the button or M after it; it never starts by itself
  const [canSound, setCanSound] = useState(false);
  const [sound, setSound] = useState(false);
  const [quiet, setQuiet] = useState(false);
  const music = useRef<Music | null>(null);
  const song = songFor(id, d.songs);
  const songNow = useRef(song);
  songNow.current = song;
  const stopped = paused || held || hidden;
  const stoppedNow = useRef(stopped);
  stoppedNow.current = stopped;
  useEffect(() => {
    setCanSound(Boolean(songFor("top", d.songs)) && musicAvailable());
    let kept = "";
    try {
      kept = window.localStorage.getItem(SOUND_KEY) ?? "";
    } catch {
      /* a browser that keeps nothing asks every time */
    }
    setQuiet(kept ? kept === "off" : window.matchMedia("(prefers-reduced-motion: reduce)").matches);
    return () => {
      music.current?.close();
      music.current = null;
    };
  }, [d]);
  const turn = useCallback((on: boolean) => {
    if (on && !music.current) {
      music.current = startMusic([...new Set(Object.values(d.songs ?? {}))], d.year, server);
      if (!music.current) return setCanSound(false);
      music.current.play(songNow.current);
      if (stoppedNow.current) music.current.pause();
    }
    music.current?.mute(!on);
    setSound(on);
    setQuiet(!on);
    try {
      window.localStorage.setItem(SOUND_KEY, on ? "on" : "off");
    } catch {
      /* the choice still holds for this visit */
    }
  }, [d, server]);
  useEffect(() => {
    if (stopped) music.current?.pause();
    else music.current?.resume();
  }, [stopped]);
  useEffect(() => {
    music.current?.play(song);
  }, [song]);

  useEffect(() => {
    const key = (e: KeyboardEvent) => {
      const control = (e.target as Element | null)?.closest?.("a, button, select");
      // a year list takes the arrows and the space itself
      if (e.metaKey || e.ctrlKey || e.altKey || control?.matches("select")) return;
      if (e.key === "ArrowRight") go(1);
      else if (e.key === "ArrowLeft") go(-1);
      else if (e.key === "Escape") window.location.assign(home);
      else if (e.key.toLowerCase() === "m" && canSound) turn(!sound);
      else if (e.key === " " && !control) {
        e.preventDefault();
        setPaused((now) => !now);
      }
    };
    window.addEventListener("keydown", key);
    return () => window.removeEventListener("keydown", key);
  }, [go, home, canSound, sound, turn]);

  // the picture is drawn once the last screen is reached, so Save and Share answer at once: a share sheet only opens straight after a tap
  const [wanted, setWanted] = useState(false);
  const [picture, setPicture] = useState<Picture>("busy");
  const [draws, setDraws] = useState(0);
  useEffect(() => {
    if (last) setWanted(true);
  }, [last]);
  useEffect(() => {
    if (!wanted) return;
    let live = true;
    setPicture("busy");
    fetch(forServer(`/api/me/image?kind=wrapped&year=${d.year}`, server), { credentials: "same-origin" })
      .then(async (answer) => {
        if (!answer.ok) throw new Error(String(answer.status));
        const file = new File([await answer.blob()], `rasmai-wrapped-${d.year}${server && `-${server}`}.png`, { type: "image/png" });
        if (live) setPicture(file);
      })
      .catch(() => live && setPicture("failed"));
    return () => {
      live = false;
    };
  }, [wanted, draws, d.year, server]);

  // a tap on either half moves a screen, a sideways swipe does too, and a finger held down holds the story
  const press = useRef<{ x: number; y: number; t: number } | null>(null);
  const holding = useRef(0);
  const down = (e: PointerEvent) => {
    if (e.button !== 0 || (e.target as Element).closest("a, button, select")) return;
    press.current = { x: e.clientX, y: e.clientY, t: e.timeStamp };
    // a tap is over before this, so only a finger that stays down holds the story and its music
    holding.current = window.setTimeout(() => setHeld(true), 200);
  };
  const drop = () => {
    press.current = null;
    window.clearTimeout(holding.current);
    setHeld(false);
  };
  const up = (e: PointerEvent) => {
    const from = press.current;
    drop();
    if (!from) return;
    const dx = e.clientX - from.x;
    const dy = e.clientY - from.y;
    if (Math.abs(dx) > 40 && Math.abs(dx) > Math.abs(dy)) go(dx < 0 ? 1 : -1);
    else if (e.timeStamp - from.t < 300 && Math.abs(dx) < 10 && Math.abs(dy) < 10) go(e.clientX > window.innerWidth / 2 ? 1 : -1);
  };

  // with music to offer, the opening waits for the choice
  const waiting = at === 0 && canSound;
  const chart = id === "top" ? d.top[0].chart : id === "best" ? d.best[0].chart : null;
  const field = FIELD[id] || STYLE_FIELD[d.style ?? "regular"];
  return (
    <div className="wrapped" data-field={field} data-paused={stopped ? "" : undefined} style={chart ? tierColour(chart) : undefined}
         onPointerDown={down} onPointerUp={up} onPointerCancel={drop}>
      <header className="w-top">
        <ol className="w-segs" aria-hidden="true">
          {ids.map((name, i) => (
            <li key={name} className={i < at ? "done" : i === at ? "on" : undefined}>
              {i === at && !last && !waiting ? <i style={{ animationDuration: `${SECONDS[name] ?? 6.5}s` }} onAnimationEnd={() => go(1)} /> : null}
            </li>
          ))}
        </ol>
        <div className="w-bar">
          <span className="w-mark">Ras<span>mai</span></span>
          {d.years.length > 1 ? (
            <select className="w-years" aria-label={t("yearPick")} value={d.year} onChange={(e) => window.location.assign(forServer(`/me/wrapped/?year=${e.target.value}`, server))}>
              {d.years.map((year) => <option key={year}>{year}</option>)}
            </select>
          ) : null}
          {canSound ? (
            <button type="button" className="w-icon" onClick={() => turn(!sound)} aria-pressed={sound} aria-label={t("music")} title={t("music")}>
              <Icon name={sound ? "sound" : "silent"} />
            </button>
          ) : null}
          {last || waiting ? null : (
            <button type="button" className="w-icon w-pause" onClick={() => setPaused(!paused)} aria-label={t(paused ? "play" : "pause")} title={t(paused ? "play" : "pause")}>
              <Icon name={paused ? "play" : "pause"} />
            </button>
          )}
          <a className="w-icon" href={home} aria-label={t("close")} title={t("close")}><Icon name="close" /></a>
        </div>
      </header>
      <main className="w-stage" aria-live="polite" aria-atomic="true">
        <section key={id} className={`w-screen s-${id}`} aria-roledescription="slide" aria-labelledby="w-lead">
          <span className="vh">{t("count", { n: at + 1, total: ids.length })}</span>
          <Screen id={id} d={d} t={t} home={home} picture={picture} onRetry={() => setDraws(draws + 1)}
                  onReplay={() => { setAt(0); setPaused(false); }}
                  begin={waiting ? (on) => { turn(on); go(1); } : null} quiet={quiet} />
        </section>
      </main>
      <button type="button" className="w-icon w-nav previous" onClick={() => go(-1)} disabled={at === 0} aria-label={t("previous")}><Icon name="previous" /></button>
      <button type="button" className="w-icon w-nav next" onClick={() => go(1)} disabled={last} aria-label={t("next")}><Icon name="next" /></button>
    </div>
  );
}

/** A year of one player's plays as a story to tap through, or the short page that says why there is none to show. */
export function Wrapped() {
  const t = useTranslations("wrapped");
  const dash = useTranslations("dash");
  const [asked, setAsked] = useState<{ year: string; server: string } | null>(null);
  const [data, setData] = useState<WrappedData | null>(null);
  const [failed, setFailed] = useState<ApiError | null>(null);
  const [queued, setQueued] = useState<QueueSpot>(null);
  const [tries, setTries] = useState(0);

  useEffect(() => {
    const params = new URLSearchParams(window.location.search);
    setAsked({ year: params.get("year") ?? "", server: params.get("server") ?? "" });
    const onQueue = (event: Event) => setQueued(((event as CustomEvent).detail ?? null) as QueueSpot);
    window.addEventListener(QUEUE_EVENT, onQueue);
    return () => window.removeEventListener(QUEUE_EVENT, onQueue);
  }, []);
  useEffect(() => {
    if (!asked) return;
    let live = true;
    setFailed(null);
    getJSON<WrappedData>(forServer(`/api/me/wrapped${asked.year ? `?year=${encodeURIComponent(asked.year)}` : ""}`, asked.server))
      .then((d) => live && setData(d))
      .catch((e: ApiError) => live && setFailed(e));
    return () => {
      live = false;
    };
  }, [asked, tries]);

  const server = asked?.server ?? "";
  const home = forServer("/me/", server);
  // outside December and January there is no Wrapped, and an old link to it leads to the dashboard
  const closed = failed?.code === "not_found";
  useEffect(() => {
    if (closed) window.location.replace(home);
  }, [closed, home]);
  if (data?.enough) return <Story d={data} server={server} home={home} />;

  const back = <a className="w-btn" href={home}>{t("share.back")}</a>;
  const years = (list: number[]) => list.map((year) => <a key={year} className="w-btn" href={forServer(`/me/wrapped/?year=${year}`, server)}>{year}</a>);
  let on = 0;
  let body: ReactNode;
  if (failed?.status === 401) {
    body = <><h1 className="w-lead">{t("state.signedOut")}</h1><p className="w-sub">{t("state.signedOutBody")}</p><div className="w-actions"><a className="w-btn main" href={home}>{t("state.signIn")}</a></div></>;
  } else if (failed?.code === "not_linked") {
    body = <><h1 className="w-lead">{t("state.notLinked")}</h1><p className="w-sub">{t("state.notLinkedBody")}</p><div className="w-actions"><a className="w-btn main" href={home}>{t("state.link")}</a></div></>;
  } else if (failed?.code === "no_year" || failed?.code === "bad_year") {
    body = (
      <>
        <h1 className="w-lead">{t("state.noYear", { year: asked?.year ?? "" })}</h1>
        <p className="w-sub">{t("state.noYearBody")}</p>
        <div className="w-actions"><a className="w-btn main" href={forServer("/me/wrapped/", server)}>{t("state.latest")}</a>{back}</div>
      </>
    );
  } else if (failed && !closed) {
    body = (
      <>
        <h1 className="w-lead">{t("state.error")}</h1>
        <p className="w-sub" role="alert"><ErrorText message={failed.message} /></p>
        <div className="w-actions"><button type="button" className="w-btn main" onClick={() => setTries(tries + 1)}>{t("state.retry")}</button>{back}</div>
      </>
    );
  } else if (data) {
    on = lit(data.plays, 10);
    body = (
      <>
        <h1 className="w-lead">{t("state.few", { year: data.year })}</h1>
        <p className="w-sub">{t("state.fewBody", { plays: data.plays, year: data.year })}</p>
        <p className="w-note">{t("state.fewNext")}</p>
        <div className="w-actions">
          <a className="w-btn main" href={`${home}#account`}>{t("state.account")}</a>
          {years(data.years.filter((year) => year !== data.year))}
          {back}
        </div>
      </>
    );
  } else {
    const wait = queued && (queued.eta < 60 ? dash("seconds", { n: Math.max(1, queued.eta) }) : dash("minutes", { n: Math.round(queued.eta / 60) }));
    body = (
      <div role="status">
        <h1 className="w-lead">{t("state.loading")}</h1>
        {queued ? <p className="w-sub">{queued.position <= 1 ? dash("queueNow") : dash("queueBusy", { position: queued.position, wait: wait ?? "" })}</p> : null}
      </div>
    );
  }
  return (
    <div className="wrapped" data-field="night">
      <header className="w-top">
        <div className="w-bar">
          <span className="w-mark">Ras<span>mai</span></span>
          <a className="w-icon" href={home} aria-label={t("close")} title={t("close")}><Icon name="close" /></a>
        </div>
      </header>
      <main className="w-stage">
        <section className="w-screen s-state">
          <div className="w-art a-open" aria-hidden="true"><Cabinet on={data || failed ? on : 8} chase={!data && !failed} /></div>
          <div className="w-text">{body}</div>
        </section>
      </main>
    </div>
  );
}
