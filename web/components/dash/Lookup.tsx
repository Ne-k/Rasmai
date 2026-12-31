import { useContext, useEffect, useRef, useState } from "react";
import dynamic from "next/dynamic";
import { useTranslations } from "next-intl";
import { ApiError, Viewing, forServer, getJSON, type ChartDetail, type LookupTarget, type Overview, type SearchHit, type SongLookup } from "./api";
import { Chip, Empty, Jacket, chartHref, openInPlace, pct } from "./bits";
import { Detail } from "./Detail";
import { PatternBrowser } from "./PatternBrowser";

// Watch the chart is off until the AstroDX folders are back on the server: its code is kept, and uncommenting this and the <Watch> line below puts the button back
// // the player's code is only fetched once someone asks to watch a chart
// const Viewer = dynamic(() => import("@/components/play/Viewer").then((m) => m.Viewer), { ssr: false });
//
// /** The chart played in the page with its song, at the speeds saved in the player's settings (the game's 4.50 when none are). */
// function Watch({ song, chart, settings }: { song: SongLookup; chart: ChartDetail; settings?: Overview["settings"] }) {
//   const t = useTranslations("lookupTab");
//   const [held, setHeld] = useState<{ maidata: string; slot: number } | null>(null);
//   const [state, setState] = useState("");      // "loading", or why it failed
//   const params = new URLSearchParams({ title: song.title, type: chart.chart_type, difficulty: chart.difficulty });
//   const load = () => {
//     setState("loading");
//     getJSON<{ maidata: string; slot: number }>(`/api/me/viewer?${params}`)
//       .then((d) => { setHeld(d); setState(""); })
//       .catch((e: Error) => setState(t("watchFailed", { why: e.message })));
//   };
//   if (held) return <Viewer maidata={held.maidata} slot={held.slot} audio={`/api/me/track?${params}`} label={`${song.title} ${chart.difficulty}`}
//     noteSpeed={Number(settings?.note_speed) || 550} touchSpeed={Number(settings?.touch_speed) || 350} />;
//   return (
//     <div className="btn-row" style={{ marginTop: 18 }}>
//       <button type="button" className="button pink" onClick={load} disabled={state === "loading"}>{state === "loading" ? t("watchLoading") : t("watch")}</button>
//       {state && state !== "loading" && <span className="hint">{state}</span>}
//     </div>
//   );
// }

/** The Look up tab: find any song, then one chart the way /chart shows it. */
export function Lookup({ target, onShown, settings, favorites, friends }: { target: LookupTarget | null; onShown: (chart: LookupTarget) => void; settings?: Overview["settings"]; favorites?: boolean; friends?: boolean }) {
  const t = useTranslations("lookupTab");
  const list = useTranslations("list");
  const [query, setQuery] = useState(target?.title ?? "");
  const [hits, setHits] = useState<SearchHit[] | null>(null);
  const server = useContext(Viewing);
  const [song, setSong] = useState<SongLookup | null>(null);
  const [selected, setSelected] = useState(0);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [browseOpen, setBrowseOpen] = useState(false);
  const [browseTag, setBrowseTag] = useState("");
  const timer = useRef<number | null>(null);
  const opening = useRef(0);      // a lookup that a newer search or lookup has overtaken must not land on the page

  // a trait on a chart page opens the browser on that trait, so "what else asks this of me" is one click
  const browseTrait = (key: string) => {
    setSong(null);
    setHits(null);
    setError("");
    setBrowseTag(key);
    setBrowseOpen(true);
  };
  const searchNow = (wanted: string) =>
    getJSON<{ songs: SearchHit[] }>(forServer(`/api/me/search?q=${encodeURIComponent(wanted)}`, server));

  const open = (title: string, type?: string, difficulty?: string, cover?: string) => {
    const mine = ++opening.current;
    setBusy(true);
    setError("");
    const params = new URLSearchParams(cover ? { cover } : { title });
    if (type) params.set("type", type);
    if (difficulty) params.set("difficulty", difficulty);
    getJSON<SongLookup>(forServer(`/api/me/chart?${params}`, server))
      .then((d) => {
        if (mine !== opening.current) return;
        setSong(d);
        setSelected(d.selected);
        setHits(null);
        setQuery(d.title);
        const chart = d.charts[d.selected];
        onShown({ title: d.title, type: chart?.chart_type, difficulty: chart?.difficulty });
        // a switch of server opens the chart again behind whatever tab is up, and the address is that tab's
        if (window.location.hash === "#chart") window.history.replaceState(null, "", chartHref(d.title, chart?.chart_type ?? "", chart?.difficulty ?? "", server));
      })
      .catch((e: ApiError) => {
        if (mine !== opening.current) return;
        setHits(null);
        if (e.status === 404 && e.code === "unknown_song") {
          const rows = (e.body.charts as { level: string; difficulty: string; accuracy: number }[] | undefined) ?? [];
          const yours = rows.map((c) => t("yourRow", { difficulty: c.difficulty, level: c.level, accuracy: c.accuracy.toFixed(4) })).join(list("sep"));
          setError(t("notInDb", { title: String(e.body.title ?? title), yours, one: String(rows.length === 1) }));
        } else setError(e.status === 404 ? t("noSong", { title }) : e.message);
      })
      .finally(() => {
        if (mine === opening.current) setBusy(false);
      });
  };

  // an answer for the server that was on show before must not touch the address
  useEffect(() => () => { opening.current++; }, []);

  // a title handed over from another tab, or from the address bar
  useEffect(() => {
    if (target) open(target.title, target.type, target.difficulty, target.cover);
  }, [target]); // eslint-disable-line react-hooks/exhaustive-deps

  const [searchError, setSearchError] = useState("");
  const search = (text: string) => {
    setQuery(text);
    opening.current++;      // a lookup still in flight belongs to the old query
    setSong(null);          // a new search is a new page: whatever chart was open goes with the old query
    setError("");
    setBusy(false);
    if (timer.current) window.clearTimeout(timer.current);
    const wanted = text.trim();
    if (wanted.length < 1) {
      setHits(null);
      return;
    }
    timer.current = window.setTimeout(() => {
      timer.current = null;
      const mine = opening.current;
      searchNow(wanted)
        .then((d) => {
          if (mine !== opening.current) return;
          setSearchError("");
          setHits(d.songs);
        })
        .catch((e: Error) => {
          if (mine !== opening.current) return;
          setSearchError(e.message);
          setHits([]);
        });
    }, 220);
  };

  // the link that opened the chart is on a tab now hidden, so whoever moves by keyboard is put at the chart's title
  const box = useRef<HTMLDivElement>(null);
  useEffect(() => {
    if (song && !busy && document.activeElement === document.body) box.current?.querySelector("h2")?.focus({ preventScroll: true });
  }, [song, busy]);

  const chart = song?.charts[selected];
  const select = (index: number) => {
    setSelected(index);
    if (song) onShown({ title: song.title, type: song.charts[index]?.chart_type, difficulty: song.charts[index]?.difficulty });
  };
  return (
    <div className="lookup" ref={box}>
      <div className="search-row">
        <input
          className="search"
          type="text"
          role="searchbox"
          placeholder={t("placeholder")}
          value={query}
          onChange={(e) => search(e.target.value)}
          onKeyDown={(e) => {
            // an Enter that picks a word in a Japanese keyboard's list is not the end of the search
            if (e.key !== "Enter" || e.nativeEvent.isComposing || !query.trim()) return;
            const wanted = query.trim();
            if (timer.current) window.clearTimeout(timer.current);
            timer.current = null;
            const mine = ++opening.current;
            // asked again rather than taken from the hits on hand, which may belong to an earlier query
            searchNow(wanted)
              .then((d) => mine === opening.current && open(d.songs[0]?.title ?? wanted))
              .catch(() => mine === opening.current && open(wanted));
          }}
          aria-label={t("label")}
          autoComplete="off"
        />
      </div>
      {hits !== null && (
        <ul className="hits">
          {hits.length === 0 && <li className="empty">{searchError ? t("searchFailed", { why: searchError }) : t("noMatches")}</li>}
          {hits.map((h) => (
            <li key={h.title} className="hit">
              <Jacket cover={h.cover} size={44} />
              <a className="hit-title" href={chartHref(h.title, "", "", server)} onClick={(e) => openInPlace(e, () => open(h.title))}>
                {h.title}
                {h.alias ? <span className="alias">{h.alias}</span> : null}
                <small>
                  {h.artist}
                  {h.charters?.length ? <span className="charter">{t("chartedBy", { who: h.charters.join(list("sep")) })}</span> : null}
                </small>
              </a>
              <div className="hit-charts">
                {h.charts.map((c) => (
                  <a
                    key={`${c.chart_type}|${c.difficulty}`}
                    href={chartHref(h.title, c.chart_type, c.difficulty, server)}
                    onClick={(e) => openInPlace(e, () => open(h.title, c.chart_type, c.difficulty))}
                    title={c.played ? `${pct(c.accuracy)} ${c.rank}` : t("neverPlayed")}
                  >
                    <span className={c.played ? "" : "faded"} style={{ display: "contents" }}>
                      <Chip difficulty={c.difficulty} level={c.level} type={c.chart_type} />
                    </span>
                  </a>
                ))}
              </div>
            </li>
          ))}
        </ul>
      )}
      {busy && <Empty>{t("looking")}</Empty>}
      {error && <Empty>{error}</Empty>}
      {!busy && !song && hits === null && !error && (
        <Empty>{t("intro")}</Empty>
      )}
      {!song && hits === null && (
        <PatternBrowser
          onOpen={(title, type, difficulty) => {
            open(title, type, difficulty);
          }}
          open={browseOpen}
          setOpen={setBrowseOpen}
          tag={browseTag}
          setTag={setBrowseTag}
        />
      )}
      {song && chart && !busy && <Detail song={song} chart={chart} selected={selected} onSelect={select} onTrait={browseTrait} favorites={favorites} friends={friends} />}
      {/* {song && chart && !busy && chart.viewer && <Watch key={`${song.title}|${chart.chart_type}|${chart.difficulty}`} song={song} chart={chart} settings={settings} />} */}
    </div>
  );
}
