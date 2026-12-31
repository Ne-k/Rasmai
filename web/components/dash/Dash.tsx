"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Support } from "@/components/Support";
import { useTranslations } from "next-intl";
import { activeTag } from "@/lib/i18n/active";
import { ApiError, QUEUE_EVENT, SIGNED_OUT_EVENT, Viewing, forServer, getJSON, postJSON, type ChartRow, type LookupTarget, type Overview, type QueueSpot, type RecentPlay, type RefreshStatus, type ServerView } from "./api";
import { Lookup } from "./Lookup";
import { Ago, Empty, ErrorText, LoadError, day, num, type OpenChart } from "./bits";
import { Areas } from "./Areas";
import { Plates } from "./Plates";
import { JudgementProfile, Traits } from "./traits";
import { Charts } from "./Charts";
import { Friends } from "./Friends";
import { NewCharts } from "./NewCharts";
import { Picks } from "./Picks";
import { Account } from "./Account";
import { LinkMaimai } from "./Identity";
import { LinkGate } from "./LinkGate";
import { ServerSwitch } from "./ServerSwitch";
import { SignInGate } from "./SignInGate";
import { AdminPanel } from "./admin/Panel";
import { Best50 } from "./Best50";
import { ratingBand } from "./band";
import { RatingPlate } from "./RatingPlate";
import { Frame } from "./Frame";
import { OverviewTab } from "./OverviewTab";
import { Recent } from "./Recent";
import { type Tab, Tabs, RefreshBar, tabsFor } from "./Tabs";
import { SaveImage, type ImageKind } from "./bits";

// the tabs the bot already draws a picture of, and which of its commands draws it
const IMAGE_FOR: Partial<Record<Tab, ImageKind[]>> = {
  overview: ["profile", "progress"],
  picks: ["analyze"],
  new: ["new"],
  traits: ["traits"],
  best50: ["best50"],
  recent: ["recent"],
};

// what the header holds on the account's own tabs while a server's scores load, or when they cannot
const NOTHING: Pick<ServerView, "profile" | "snapshot"> = {
  profile: { name: "", rating: 0, dan: "", title: "", totalPlayCount: 0, updatedAt: "" },
  snapshot: { recordedAt: "", best50: 0, newTotal: 0, oldTotal: 0, charts: 0 },
};

function QueueNote({ spot }: { spot: NonNullable<QueueSpot> }) {
  const t = useTranslations("dash");
  const wait = spot.eta < 60 ? t("seconds", { n: Math.max(1, spot.eta) }) : t("minutes", { n: Math.round(spot.eta / 60) });
  return (
    <div className="notice" role="status" aria-live="polite">
      {spot.position <= 1
        ? t("queueNow")
        : t("queueBusy", { position: spot.position, wait })}
    </div>
  );
}

export function Dash() {
  const t = useTranslations("dash");
  const auth = useTranslations("auth");
  const acct = useTranslations("account");
  const kamai = useTranslations("kamaitachi");
  const servers = useTranslations("serverSwitch");
  const [me, setMe] = useState<Overview | null>(null);
  const [signedOut, setSignedOut] = useState(false);
  // /me/?setup=1 is where a brand-new account lands, to be walked through linking maimai
  const [setup, setSetup] = useState(false);
  const [oauth, setOauth] = useState(true);
  const [google, setGoogle] = useState(false);
  const [turnstile, setTurnstile] = useState("");
  const [error, setError] = useState("");
  // back from approving Rasmai on Kamaitachi, which may be in a browser that never signed in here
  const [connected, setConnected] = useState(false);
  const [tab, setTab] = useState<Tab>("overview");
  const [charts, setCharts] = useState<ChartRow[] | null>(null);
  const [chartsError, setChartsError] = useState("");
  const [recent, setRecent] = useState<RecentPlay[] | null>(null);
  const [recentError, setRecentError] = useState("");
  const [refresh, setRefresh] = useState<RefreshStatus | null>(null);
  const [starting, setStarting] = useState(false);
  const [startError, setStartError] = useState("");
  const [lookup, setLookup] = useState<LookupTarget | null>(null);
  // the chart the Look up tab ended up on, which a search in there changes without telling `lookup`
  const shownChart = useRef<LookupTarget | null>(null);
  useEffect(() => {
    shownChart.current = lookup;
  }, [lookup]);
  const [chartName, setChartName] = useState("");
  // the link a chart was opened from, which takes the focus back on the way back
  const openedFrom = useRef<HTMLElement | null>(null);
  const [areaFocus, setAreaFocus] = useState("");
  // tabs stay mounted once opened, so filters, paging and fetched data survive a trip to another tab
  const [visited, setVisited] = useState<Set<Tab>>(() => new Set(["overview"]));
  const pollFailures = useRef(0);
  // the private server the address asks for; one the person has no scores on shows what the page shows without it
  const [server, setServer] = useState("");
  const [view, setView] = useState<ServerView | null>(null);
  const [viewError, setViewError] = useState("");
  const [reads, setReads] = useState(0);
  const [reading, setReading] = useState("");
  const [readFailed, setReadFailed] = useState({ server: "", message: "" });
  const options = me ? (me.linked && !me.home ? ["", ...(me.servers ?? [])] : (me.servers ?? [])) : [];
  const at = options.includes(server) ? server : (options[0] ?? "");
  const ready = Boolean(me && (me.linked || options.length));

  const load = useCallback(() => {
    getJSON<Overview>("/api/me")
      .then((data) => {
        setMe(data);
        setSignedOut(false);
        setRefresh(data.refresh ?? null);
      })
      .catch((e: ApiError) => {
        if (e.status === 401) {
          setSignedOut(true);
          setOauth(Boolean(e.body?.oauth));
          setGoogle(Boolean(e.body?.google));
          setTurnstile(String(e.body?.turnstile ?? ""));
        } else setError(e.message);
      });
  }, []);

  // while the bot builds this person's analysis behind other people's, the page says where they are in line
  const [queued, setQueued] = useState<QueueSpot>(null);
  useEffect(() => {
    const onQueue = (event: Event) => setQueued(((event as CustomEvent).detail ?? null) as QueueSpot);
    window.addEventListener(QUEUE_EVENT, onQueue);
    return () => window.removeEventListener(QUEUE_EVENT, onQueue);
  }, []);

  // any API call that answers 401 sends the dashboard back to the sign-in gate, whichever tab made it
  useEffect(() => {
    const onSignedOut = (event: Event) => {
      const body = ((event as CustomEvent).detail ?? {}) as Record<string, unknown>;
      setSignedOut(true);
      if ("oauth" in body) setOauth(Boolean(body.oauth));
      if ("google" in body) setGoogle(Boolean(body.google));
      if ("turnstile" in body) setTurnstile(String(body.turnstile ?? ""));
    };
    window.addEventListener(SIGNED_OUT_EVENT, onSignedOut);
    return () => window.removeEventListener(SIGNED_OUT_EVENT, onSignedOut);
  }, []);

  // the address carries the tab and the chart on show, so Back and Forward move between them
  const applyLocation = useCallback(() => {
    const params = new URLSearchParams(window.location.search);
    setServer(params.get("server") ?? "");
    const hash = window.location.hash.replace("#", "") as Tab;
    const wanted = params.get("chart");
    const cover = params.get("cover");
    if (wanted || cover) {
      setLookup({ title: wanted ?? "", cover: cover ?? undefined, type: params.get("type") ?? undefined, difficulty: params.get("difficulty") ?? undefined });
      setTab("chart");
      setVisited((v) => new Set(v).add("chart"));
      return;
    }
    const area = params.get("area");
    if (area) {
      setAreaFocus(area);
      setTab("areas");
      setVisited((v) => new Set(v).add("areas"));
      return;
    }
    const next: Tab = tabsFor(true).includes(hash) ? hash : "overview";
    setTab(next);
    setVisited((v) => new Set(v).add(next));
  }, []);

  useEffect(() => {
    const back = (e: PopStateEvent) => {
      applyLocation();
      const y = e.state?.y;
      if (typeof y !== "number") return;
      // the tab has to be drawn again before the page is long enough to scroll
      requestAnimationFrame(() => requestAnimationFrame(() => {
        window.scrollTo({ top: y });
        openedFrom.current?.focus({ preventScroll: true });
      }));
    };
    window.addEventListener("popstate", back);
    return () => window.removeEventListener("popstate", back);
  }, [applyLocation]);

  useEffect(() => {
    load();
    const params = new URLSearchParams(window.location.search);
    setSetup(params.get("setup") === "1");
    const kind = params.get("error");
    if (kind && t.has(`signInErrors.${kind}` as never)) setError(t(`signInErrors.${kind}` as never));
    else if (kind && auth.has(`errors.${kind}` as never)) setError(auth(`errors.${kind}` as never));
    if (params.get("kamaitachi") === "connected") {
      setConnected(true);
      // said once: a reload or a copied address should not say it again
      params.delete("kamaitachi");
      window.history.replaceState(null, "", `${window.location.pathname}${params.toString() ? `?${params}` : ""}${window.location.hash}`);
    }
    applyLocation();
  }, [load, applyLocation, t, auth]);

  // an answer about a server the page has moved on from is dropped
  const asked = useRef(at);
  useEffect(() => {
    asked.current = at;
    setCharts(null);
    setChartsError("");
    setRecent(null);
    setRecentError("");
  }, [at]);
  useEffect(() => {
    if (!at) return;
    let live = true;
    setViewError("");
    getJSON<ServerView>(forServer("/api/me/server", at))
      .then((d) => live && setView(d))
      .catch((e: ApiError) => live && setViewError(e.message));
    return () => {
      live = false;
    };
  }, [at, reads]);

  const readServer = useCallback((name: string) => {
    setReading(name);
    setReadFailed({ server: "", message: "" });
    postJSON<{ changed: boolean }>("/api/me/server", { server: name })
      .then((d) => {
        if (asked.current !== name) return;
        if (d.changed) {
          setCharts(null);
          setChartsError("");
        }
        setRecent(null);
        setRecentError("");
      })
      .catch((e: ApiError) => {
        // a sign-in the server refused is said by the view itself, once loaded again
        if (e.code !== "relink") setReadFailed({ server: name, message: e.code === "unread" ? servers("unread", { server: name }) : e.message });
      })
      .finally(() => {
        setReading((now) => (now === name ? "" : now));      // another server's read may have started since
        setReads((n) => n + 1);
      });
  }, [servers]);
  // an old copy is read again behind the scores already on show, once per visit
  const renewed = useRef(new Set<string>());
  useEffect(() => {
    if (!view?.stale || view.server !== at || renewed.current.has(at)) return;
    renewed.current.add(at);
    readServer(at);
  }, [view, at, readServer]);

  const loadCharts = useCallback(() => {
    setChartsError("");
    getJSON<{ charts: ChartRow[] }>(forServer("/api/me/charts", at))
      .then((d) => asked.current === at && setCharts(d.charts))
      .catch((e: ApiError) => asked.current === at && setChartsError(e.message));
  }, [at]);
  useEffect(() => {
    if (!ready || charts !== null || chartsError) return;
    loadCharts();
  }, [ready, charts, chartsError, loadCharts]);

  const loadRecent = useCallback(() => {
    setRecentError("");
    getJSON<{ plays: RecentPlay[] }>(forServer("/api/me/recent", at))
      .then((d) => asked.current === at && setRecent(d.plays))
      .catch((e: ApiError) => asked.current === at && setRecentError(e.message));
  }, [at]);
  useEffect(() => {
    if (tab !== "recent" || !ready || recent !== null || recentError) return;
    loadRecent();
  }, [tab, ready, recent, recentError, loadRecent]);

  const startRefresh = () => {
    setStarting(true);
    setStartError("");
    postJSON<RefreshStatus>("/api/me/refresh")
      .then(setRefresh)
      .catch((e: ApiError) => setStartError(e.message))
      .finally(() => setStarting(false));
  };
  // follow a running refresh, then reload everything once it lands; a bot that stops answering ends the wait
  useEffect(() => {
    if (!refresh?.running) return;
    pollFailures.current = 0;
    const timer = setInterval(() => {
      getJSON<RefreshStatus>("/api/me/refresh")
        .then((s) => {
          pollFailures.current = 0;
          setRefresh(s);
          if (!s.running) {
            setCharts(null);
            setRecent(null);
            load();
          }
        })
        .catch((e: ApiError) => {
          pollFailures.current += 1;
          if (pollFailures.current >= 5 || e.status === 401) {
            setRefresh({ running: false, stage: "failed", error: t("lostConnection") });
          }
        });
    }, 1500);
    return () => clearInterval(timer);
  }, [refresh, load, t]);

  useEffect(() => {
    if (!me || signedOut) return;
    // spaces as the browser keeps them in a title, or the comparison below would never settle
    const wanted = `${tab === "chart" && chartName ? chartName : t(`tabs.${tab}`)} · Rasmai`.replace(/\s+/g, " ").trim();
    const put = () => {
      if (document.title !== wanted) document.title = wanted;
    };
    put();
    // Next writes the page's own title again once the page has settled
    const watch = new MutationObserver(put);
    watch.observe(document.head, { childList: true, subtree: true, characterData: true });
    return () => watch.disconnect();
  }, [me, signedOut, tab, chartName, t]);

  // where the page was is kept with its place in the history, for Back to return to
  const keepPlace = () => window.history.replaceState({ ...window.history.state, y: window.scrollY }, "");
  const show = (t: Tab) => {
    setTab(t);
    setVisited((v) => (v.has(t) ? v : new Set(v).add(t)));
    if (t === tab) return;
    const from = window.scrollY;
    window.scrollTo({ top: 0 });
    // where the tabs stay in view, only as far up as the place they stick; that place can only be measured with the page at the top
    const bar = document.querySelector(".tabs-top");
    if (!bar || getComputedStyle(bar).position !== "sticky") return;
    const top = Math.min(from, window.scrollY + bar.getBoundingClientRect().top);
    window.scrollTo({ top });
    // again once the new tab is drawn: scroll anchoring moves the page when the bar loses or gains its second row
    requestAnimationFrame(() => window.scrollTo({ top }));
  };
  // the chart tab's address names the chart on show, and only that: an area link's query must not ride along
  const chartAddress = (target: LookupTarget, on = server) => {
    const params = new URLSearchParams(target.cover ? { cover: target.cover } : { chart: target.title });
    if (target.type) params.set("type", target.type);
    if (target.difficulty) params.set("difficulty", target.difficulty);
    return `${forServer(`${window.location.pathname}?${params}`, on)}#chart`;
  };
  const address = (t: Tab, on = server) => (t === "chart" && shownChart.current ? chartAddress(shownChart.current, on) : `${forServer(window.location.pathname, on)}#${t}`);
  const pick = (t: Tab) => {
    if (t === tab) return;
    keepPlace();
    openedFrom.current = null;
    show(t);
    window.history.pushState(null, "", address(t));
  };
  const pickServer = (name: string) => {
    if (name === at) return;
    const on = name === options[0] ? "" : name;
    setServer(on);
    setLookup(shownChart.current);
    window.history.pushState(null, "", address(open, on));
  };
  const openChart: OpenChart = (title, type, difficulty) => {
    keepPlace();
    openedFrom.current = document.activeElement as HTMLElement | null;
    setLookup({ title, type, difficulty });
    show("chart");
    window.history.pushState(null, "", chartAddress({ title, type, difficulty }));
  };
  const signOut = () => postJSON("/auth/logout").then(() => window.location.assign("/")).catch((e: Error) => setError(e.message));

  if (signedOut) {
    return (
      <Frame>
        <SignInGate oauth={oauth} google={google} turnstile={turnstile} error={error} onError={setError} notice={connected ? kamai("connectedSignedOut") : ""} />
      </Frame>
    );
  }
  if (!me) {
    return (
      <Frame>
        <div className="gate">{error ? <><p className="hint"><ErrorText message={error} /></p><Support /></> : queued ? <QueueNote spot={queued} /> : <p className="hint">{t("loading")}</p>}</div>
      </Frame>
    );
  }
  const banner = error ? (
    <div className="notice" role="alert">
      <ErrorText message={error} />
    </div>
  ) : connected && me.kamaitachi ? (
    <div className="notice ok" role="status">
      <span>{kamai.rich("connected", { name: me.kamaitachi, b: (c) => <b>{c}</b> })}</span>
    </div>
  ) : me.sessionDeletesAt && !me.sessionExpired ? (
    // nothing linked works and no maimai sign-in ran out, so the relink notice does not show: a site-only account gets no DM either
    <div className="notice" role="status">
      <span>{acct("idleWeb", { until: new Date(me.sessionDeletesAt).toLocaleDateString(activeTag(), { day: "numeric", month: "short", year: "numeric" }) })}</span>
    </div>
  ) : null;
  if (!ready || (setup && !me.linked)) {
    return (
      <Frame user={me.user} onSignOut={signOut}>
        <LinkGate me={me} setup={setup} banner={banner} />
      </Frame>
    );
  }

  // an account that follows a Kamaitachi profile alone has never had its map read, and may hold no dated plays: a tab with
  // nothing in it is left out, and an address that names one opens the overview. Friends are read with the maimai sign-in
  // and the map is the official game's, so neither says anything about a private server
  const seen = view?.server === at ? view : null;
  const shown: Overview = at && seen ? { ...me, ...seen } : me;
  const hidden: Tab[] = at || !me.maimai ? ["friends", ...(shown.playHistory ? [] : ["recent" as Tab]), ...(me.hasAreas && !at ? [] : ["areas" as Tab])] : [];
  const open = hidden.includes(tab) ? "overview" : tab;
  const switcher = options.length > 1 || at ? (
    <ServerSwitch me={me} options={options} at={at} view={seen} reading={reading === at} failed={readFailed.server === at ? readFailed.message : ""}
                  onPick={pickServer} onRead={() => readServer(at)} onSources={() => pick("account")} />
  ) : null;
  // the account's own tabs need nothing from the server, so they stay open while its scores load or there are none
  const own = open === "account" || open === "admin";
  const waiting = at && !own && !seen?.snapshot?.charts;
  // never the official numbers under a server's name
  const p = at ? (seen?.profile ?? (own ? NOTHING.profile : undefined)) : me.profile;
  const s = at ? (seen?.snapshot ?? (own ? NOTHING.snapshot : undefined)) : me.snapshot;
  if (!p || !s || waiting) {
    return (
      <Frame user={me.user} onSignOut={signOut}>
        {banner}
        {switcher}
        {queued && <QueueNote spot={queued} />}
        <main className="panel">
          {viewError ? <LoadError what={at} message={viewError} onRetry={() => setReads(reads + 1)} />
            : <Empty>{seen && reading !== at ? servers("none", { server: at }) : t("loading")}</Empty>}
          {(seen || viewError || queued) && <button type="button" className="button ghost" onClick={() => pick("account")}>{t("tabs.account")}</button>}
        </main>
      </Frame>
    );
  }
  const band = ratingBand(p.rating).key;
  return (
    <Frame user={me.user} onSignOut={signOut}>
      <Viewing.Provider value={at}>
      {banner}
      {switcher}
      {me.sessionExpired ? <SessionExpired since={me.sessionExpired} deletesAt={me.sessionDeletesAt} /> : null}
      <section className="ident">
        <div className="ident-who">
          <div className="label">
            {at || <>{me.region?.toUpperCase()} · <Ago iso={p.updatedAt} prefix={t("updated")} /></>}
          </div>
          <h1>{p.name || "—"}</h1>
          <div className="ident-sub mono">
            {at ? t("plays", { n: num(shown.playHistory) }) : `${[...new Set([p.dan, p.title].filter(Boolean))].join(" · ") || t("noTitle")} · ${t("plays", { n: num(p.totalPlayCount) })}`}
          </div>
          {p.nameplate ? (
            <img className="nameplate" src={p.nameplate} alt="" width={360} height={58}
                 onError={(e) => { e.currentTarget.hidden = true; }} />
          ) : null}
          {shown.sinceLast && (shown.sinceLast.plays > 0 || shown.sinceLast.ratingDelta !== 0) && (
            <div className="since mono">
              {t("since", {
                day: day(shown.sinceLast.since),
                moved: String(shown.sinceLast.ratingDelta !== 0),
                delta: `${shown.sinceLast.ratingDelta > 0 ? "+" : ""}${shown.sinceLast.ratingDelta}`,
                plays: shown.sinceLast.plays,
                newBests: shown.sinceLast.newBests,
              })}
            </div>
          )}
        </div>
        <div className="readout big">
          <span className="lbl">{t("rating")} · {t.has(`bands.${band}` as never) ? t(`bands.${band}` as never) : band}</span>
          <span className="val">
            <RatingPlate rating={p.rating} />
          </span>
          {/* nearly always the rating over again; it says something only while the two disagree */}
          {s.best50 !== p.rating && (
            <>
              <span className="lbl">{t("best50")}</span>
              <span className="val">{num(s.best50)}</span>
            </>
          )}
          <span className="lbl">{t("newOld")}</span>
          <span className="val pair">
            <span>{num(s.newTotal)}</span>
            <span className="sep">·</span>
            <span>{num(s.oldTotal)}</span>
          </span>
        </div>
      </section>

      <Tabs current={open} onPick={pick} admin={me.admin} hidden={hidden} />

      {IMAGE_FOR[open] && (
        <div className="tab-tools">
          {IMAGE_FOR[open]!.filter((kind) => !at || kind !== "progress").map((kind) => (
            <SaveImage key={kind} kind={kind} ready={Boolean(shown.analysis)} />
          ))}
        </div>
      )}

      {refresh?.running && <RefreshBar status={refresh} />}
      {queued && <QueueNote spot={queued} />}

      <main className="panel">
        <div hidden={open !== "overview"}>
          <OverviewTab me={shown} charts={charts} chartsError={chartsError} onRetry={loadCharts} onAccount={() => pick("account")}
                       refresh={refresh} starting={starting} startError={startError} onRefresh={startRefresh} />
        </div>
        {visited.has("picks") && (
          <div hidden={open !== "picks"}>
            <Picks key={`${at}|${p.updatedAt}`} initial={String(shown.settings?.challenge ?? "balanced")} onOpen={openChart} favorites={!at && me.favorites?.on} />
          </div>
        )}
        {visited.has("new") && (
          <div hidden={open !== "new"}>
            <NewCharts
              key={`${at}|${p.updatedAt}`}
              initialChallenge={String(shown.settings?.challenge ?? "balanced")}
              initialDifficulty={String(shown.settings?.new_difficulty ?? "any")}
              onOpen={openChart}
              favorites={!at && me.favorites?.on}
            />
          </div>
        )}
        {visited.has("best50") && (
          <div hidden={open !== "best50"}>
            {chartsError ? <LoadError what={t("yourCharts")} message={chartsError} onRetry={loadCharts} /> : <Best50 charts={charts} cutoffs={shown.analysis?.best50} onOpen={openChart} />}
          </div>
        )}
        {visited.has("charts") && (
          <div hidden={open !== "charts"}>
            {chartsError ? <LoadError what={t("yourCharts")} message={chartsError} onRetry={loadCharts} /> : charts ? <Charts rows={charts} onOpen={openChart} /> : <Empty>{t("loadingCharts")}</Empty>}
          </div>
        )}
        {visited.has("chart") && (
          <div hidden={open !== "chart"}>
            <Lookup key={at} target={lookup} onShown={(chart) => { shownChart.current = chart; setChartName(chart.title); }} settings={shown.settings} favorites={!at && me.favorites?.on} friends={me.maimai !== false && !at} />
          </div>
        )}
        {visited.has("recent") && (
          <div hidden={open !== "recent"}>
            {recentError ? <LoadError what={t("yourHistory")} message={recentError} onRetry={loadRecent} /> : <Recent key={at} plays={recent} total={shown.playHistory ?? 0} onOpen={openChart} />}
          </div>
        )}
        {visited.has("traits") && (
          <div hidden={open !== "traits"}>
            <Traits
              key={at}
              traits={shown.analysis?.profile?.traits ?? []}
              axes={shown.analysis?.profile?.traitAxes ?? []}
              families={shown.analysis?.profile?.traitFamilies ?? []}
              charts={Number(shown.analysis?.profile?.sampleSize ?? 0)}
              practice={shown.analysis?.traitPractice ?? []}
              onOpen={openChart}
            />
            {!at && <JudgementProfile data={me.judgements ?? null} />}
          </div>
        )}
        {visited.has("plates") && (
          <div hidden={open !== "plates"}>
            <Plates key={`${at}|${p.updatedAt}`} onOpen={openChart} />
          </div>
        )}
        {visited.has("friends") && (
          <div hidden={open !== "friends"}>
            <Friends onOpen={openChart} />
          </div>
        )}
        {visited.has("areas") && (
          <div hidden={open !== "areas"}>
            <Areas key={me.profile?.updatedAt ?? ""} focus={areaFocus} />
          </div>
        )}
        {visited.has("account") && (
          <div hidden={open !== "account"}>
            {me.linked ? <Account me={me} refresh={refresh} starting={starting} startError={startError} onRefresh={startRefresh} onFavorites={(favorites) => setMe({ ...me, favorites })}
                                 onSettings={(settings) => setMe((now) => now && { ...now, settings })} /> : <LinkGate me={me} setup={false} banner={null} />}
          </div>
        )}
        {me.admin && visited.has("admin") && (
          <div hidden={open !== "admin"}>
            <AdminPanel />
          </div>
        )}
      </main>
      </Viewing.Provider>
    </Frame>
  );
}

/** Shown above everything when maimai DX NET has refused the saved sign-in: reads stop until it is linked again. */
function SessionExpired({ since, deletesAt }: { since: string; deletesAt?: string }) {
  const acct = useTranslations("account");
  const when = new Date(since);
  const on = Number.isNaN(when.getTime()) ? "" : when.toLocaleDateString(activeTag(), { day: "numeric", month: "short" });
  const gone = deletesAt ? new Date(deletesAt) : null;
  const until = gone && !Number.isNaN(gone.getTime())
    ? gone.toLocaleDateString(activeTag(), { day: "numeric", month: "short", year: "numeric" })
    : "";
  return (
    // the band at the top of every page links here
    <aside className="expired" id="relink" role="status">
      {acct.rich("expiredWeb", { on: on || "none", until: until || "none", b: (c) => <b>{c}</b> })}
      <LinkMaimai />
    </aside>
  );
}
