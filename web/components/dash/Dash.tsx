"use client";

import { useCallback, useEffect, useRef, useState } from "react";
import { Support } from "@/components/Support";
import { useTranslations } from "next-intl";
import { activeTag } from "@/lib/i18n/active";
import { ApiError, QUEUE_EVENT, SIGNED_OUT_EVENT, getJSON, postJSON, type ChartRow, type LookupTarget, type Overview, type QueueSpot, type RecentPlay, type RefreshStatus } from "./api";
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
  const [lookup, setLookup] = useState<LookupTarget | null>(null);
  const [areaFocus, setAreaFocus] = useState("");
  // tabs stay mounted once opened, so filters, paging and fetched data survive a trip to another tab
  const [visited, setVisited] = useState<Set<Tab>>(() => new Set(["overview"]));
  const pollFailures = useRef(0);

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
    window.addEventListener("popstate", applyLocation);
    return () => window.removeEventListener("popstate", applyLocation);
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

  const loadCharts = useCallback(() => {
    setChartsError("");
    getJSON<{ charts: ChartRow[] }>("/api/me/charts")
      .then((d) => setCharts(d.charts))
      .catch((e: ApiError) => setChartsError(e.message));
  }, []);
  useEffect(() => {
    if (!me?.linked || charts !== null || chartsError) return;
    loadCharts();
  }, [me, charts, chartsError, loadCharts]);

  const loadRecent = useCallback(() => {
    setRecentError("");
    getJSON<{ plays: RecentPlay[] }>("/api/me/recent")
      .then((d) => setRecent(d.plays))
      .catch((e: ApiError) => setRecentError(e.message));
  }, []);
  useEffect(() => {
    if (tab !== "recent" || !me?.linked || recent !== null || recentError) return;
    loadRecent();
  }, [tab, me, recent, recentError, loadRecent]);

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

  const show = (t: Tab) => {
    setTab(t);
    setVisited((v) => (v.has(t) ? v : new Set(v).add(t)));
    if (t !== tab) window.scrollTo({ top: 0 });
  };
  // the chart tab's address names the chart on show, and only that: an area link's query must not ride along
  const chartAddress = (target: LookupTarget) => {
    const params = new URLSearchParams(target.cover ? { cover: target.cover } : { chart: target.title });
    if (target.type) params.set("type", target.type);
    if (target.difficulty) params.set("difficulty", target.difficulty);
    return `${window.location.pathname}?${params}#chart`;
  };
  const pick = (t: Tab) => {
    if (t === tab) return;
    show(t);
    window.history.pushState(null, "", t === "chart" && lookup ? chartAddress(lookup) : `${window.location.pathname}#${t}`);
  };
  const openChart: OpenChart = (title, type, difficulty) => {
    setLookup({ title, type, difficulty });
    show("chart");
    window.history.pushState(null, "", `${window.location.pathname}?chart=${encodeURIComponent(title)}&type=${type}&difficulty=${difficulty}#chart`);
  };
  const signOut = () => postJSON("/auth/logout").then(() => window.location.assign("/"));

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
  ) : null;
  if (!me.linked) {
    return (
      <Frame user={me.user} onSignOut={signOut}>
        <LinkGate me={me} setup={setup} banner={banner} />
      </Frame>
    );
  }

  // an account that follows a Kamaitachi profile alone has never had its map read, and may hold no dated plays: a tab with
  // nothing in it is left out, and an address that names one opens the overview. Friends are read with the maimai sign-in
  const hidden: Tab[] = me.maimai === false ? ["friends", ...(me.playHistory ? [] : ["recent" as Tab]), ...(me.hasAreas ? [] : ["areas" as Tab])] : [];
  const open = hidden.includes(tab) ? "overview" : tab;
  const p = me.profile!;
  const s = me.snapshot!;
  const band = ratingBand(p.rating).key;
  return (
    <Frame user={me.user} onSignOut={signOut}>
      {banner}
      {me.sessionExpired ? <SessionExpired since={me.sessionExpired} deletesAt={me.sessionDeletesAt} /> : null}
      <section className="ident">
        <div className="ident-who">
          <div className="label">
            {me.region?.toUpperCase()} · <Ago iso={p.updatedAt} prefix={t("updated")} />
          </div>
          <h1>{p.name || "—"}</h1>
          <div className="ident-sub mono">
            {[...new Set([p.dan, p.title].filter(Boolean))].join(" · ") || t("noTitle")} · {t("plays", { n: num(p.totalPlayCount) })}
          </div>
          {p.nameplate ? (
            <img className="nameplate" src={p.nameplate} alt="" width={360} height={58}
                 onError={(e) => { e.currentTarget.hidden = true; }} />
          ) : null}
          {me.sinceLast && (me.sinceLast.plays > 0 || me.sinceLast.ratingDelta !== 0) && (
            <div className="since mono">
              {t("since", {
                day: day(me.sinceLast.since),
                moved: String(me.sinceLast.ratingDelta !== 0),
                delta: `${me.sinceLast.ratingDelta > 0 ? "+" : ""}${me.sinceLast.ratingDelta}`,
                plays: me.sinceLast.plays,
                newBests: me.sinceLast.newBests,
              })}
            </div>
          )}
        </div>
        <div className="readout big">
          <span className="lbl">{t("rating")} · {t.has(`bands.${band}` as never) ? t(`bands.${band}` as never) : band}</span>
          <span className="val">
            <RatingPlate rating={p.rating} />
          </span>
          <span className="lbl">{t("best50")}</span>
          <span className="val">{num(s.best50)}</span>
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
          {IMAGE_FOR[open]!.map((kind) => (
            <SaveImage key={kind} kind={kind} ready={Boolean(me.analysis)} />
          ))}
        </div>
      )}

      {refresh?.running && <RefreshBar status={refresh} />}
      {queued && <QueueNote spot={queued} />}

      <main className="panel">
        <div hidden={open !== "overview"}>
          <OverviewTab me={me} charts={charts} chartsError={chartsError} onRetry={loadCharts} onAccount={() => pick("account")} />
        </div>
        {visited.has("picks") && (
          <div hidden={open !== "picks"}>
            <Picks key={me.profile?.updatedAt ?? ""} initial={String(me.settings?.challenge ?? "balanced")} onOpen={openChart} favorites={me.favorites?.on} />
          </div>
        )}
        {visited.has("new") && (
          <div hidden={open !== "new"}>
            <NewCharts
              key={me.profile?.updatedAt ?? ""}
              initialChallenge={String(me.settings?.challenge ?? "balanced")}
              initialDifficulty={String(me.settings?.new_difficulty ?? "any")}
              onOpen={openChart}
              favorites={me.favorites?.on}
            />
          </div>
        )}
        {visited.has("best50") && (
          <div hidden={open !== "best50"}>
            {chartsError ? <LoadError what={t("yourCharts")} message={chartsError} onRetry={loadCharts} /> : <Best50 charts={charts} cutoffs={me.analysis?.best50} onOpen={openChart} />}
          </div>
        )}
        {visited.has("charts") && (
          <div hidden={open !== "charts"}>
            {chartsError ? <LoadError what={t("yourCharts")} message={chartsError} onRetry={loadCharts} /> : charts ? <Charts rows={charts} onOpen={openChart} /> : <Empty>{t("loadingCharts")}</Empty>}
          </div>
        )}
        {visited.has("chart") && (
          <div hidden={open !== "chart"}>
            <Lookup target={lookup} settings={me.settings} favorites={me.favorites?.on} friends={me.maimai !== false} />
          </div>
        )}
        {visited.has("recent") && (
          <div hidden={open !== "recent"}>
            {recentError ? <LoadError what={t("yourHistory")} message={recentError} onRetry={loadRecent} /> : <Recent plays={recent} total={me.playHistory ?? 0} onOpen={openChart} />}
          </div>
        )}
        {visited.has("traits") && (
          <div hidden={open !== "traits"}>
            <Traits
              traits={me.analysis?.profile?.traits ?? []}
              axes={me.analysis?.profile?.traitAxes ?? []}
              families={me.analysis?.profile?.traitFamilies ?? []}
              charts={Number(me.analysis?.profile?.sampleSize ?? 0)}
              practice={me.analysis?.traitPractice ?? []}
              onOpen={openChart}
            />
            <JudgementProfile data={me.judgements ?? null} />
          </div>
        )}
        {visited.has("plates") && (
          <div hidden={open !== "plates"}>
            <Plates key={me.profile?.updatedAt ?? ""} onOpen={openChart} />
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
            <Account me={me} refresh={refresh} onRefresh={(st) => setRefresh(st)} onFavorites={(favorites) => setMe({ ...me, favorites })} />
          </div>
        )}
        {me.admin && visited.has("admin") && (
          <div hidden={open !== "admin"}>
            <AdminPanel />
          </div>
        )}
      </main>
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
