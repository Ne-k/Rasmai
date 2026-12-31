import { useEffect, useMemo, useState } from "react";
import { useTranslations } from "next-intl";
import { getJSON, postJSON, type Friend, type FriendScore } from "./api";
import { Chip, Empty, ErrorText, Jacket, Label, Lamp, Rank, TitleLink, num, pct, type OpenChart } from "./bits";

const DIFFS = ["remaster", "master", "expert", "advanced", "basic"];
const LEVELS = ["15", "14+", "14", "13+", "13", "12+", "12", "11+", "11", "10+", "10", "9+", "9", "8+", "8", "7+", "7", "6", "5", "4", "3", "2", "1"];
const WHO = ["all", "they", "you", "unplayed"] as const;
const SORTS = ["rating", "theirs", "constant", "behind", "ahead"] as const;
// scores are kept to four decimals, so anything closer than this is a tie
const TIE = 0.00005;

/** What the player is ahead by; null on a chart they have not played. */
const lead = (row: FriendScore) => (row.mine === null ? null : row.mine - row.theirs);

/** A friend's scores on DX NET beside the player's own. Each read is a live request to maimai DX NET, so nothing here asks for
 *  one but a press, and the filters under the scores work on the page already read. */
export function Friends({ onOpen }: { onOpen?: OpenChart }) {
  const t = useTranslations("friendsTab");
  const c = useTranslations("cols");
  const look = useTranslations("lookupTab");
  const n = useTranslations("newTab");
  const [friends, setFriends] = useState<Friend[] | null>(null);
  const [friend, setFriend] = useState("");
  const [level, setLevel] = useState("");
  const [diff, setDiff] = useState("master");
  const [read, setRead] = useState<{ name: string; scores: FriendScore[] } | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const [query, setQuery] = useState("");
  const [titles, setTitles] = useState<string[]>([]);
  const [who, setWho] = useState<(typeof WHO)[number]>("all");
  const [sort, setSort] = useState<(typeof SORTS)[number]>("rating");
  const [shown, setShown] = useState(100);

  const [searchError, setSearchError] = useState("");
  // the bot's title search knows romaji and English names, which the titles on the page do not
  useEffect(() => {
    const wanted = query.trim();
    setTitles([]);
    setSearchError("");
    if (!wanted) return;
    let stale = false;
    const timer = window.setTimeout(() => {
      getJSON<{ titles: string[] }>(`/api/me/titles?q=${encodeURIComponent(wanted)}`)
        .then((found) => !stale && setTitles(found.titles))
        .catch((e: Error) => !stale && setSearchError(e.message));
    }, 220);
    return () => {
      stale = true;
      window.clearTimeout(timer);
    };
  }, [query]);

  const press = <T,>(body: object, done: (answer: T) => void) => {
    setBusy(true);
    setError("");
    postJSON<T>("/api/me/friends", body)
      .then(done)
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  const list = () =>
    press<{ friends: Friend[] }>({}, (answer) => {
      setFriends(answer.friends);
      setFriend(answer.friends[0]?.idx ?? "");
    });
  const scores = () => {
    const name = friends?.find((f) => f.idx === friend)?.name ?? "";
    press<{ scores: FriendScore[] }>({ friend, level, difficulty: diff }, (answer) => {
      setRead({ name, scores: answer.scores });
      setShown(100);
    });
  };

  const filtered = useMemo(() => {
    const q = query.trim().toLowerCase();
    const constant = /^\d{1,2}\.\d$/.test(q) ? Number(q) : null;
    const typed = /^\d{1,2}\+?$/.test(q) ? q : null;
    const out = (read?.scores ?? []).filter((row) => {
      const ahead = lead(row);
      if (who === "they" && !(ahead !== null && ahead <= -TIE)) return false;
      if (who === "you" && !(ahead !== null && ahead >= TIE)) return false;
      if (who === "unplayed" && ahead !== null) return false;
      if (constant !== null) return Math.abs(row.constant - constant) < 0.05;
      if (typed !== null) return row.level === typed;
      return !q || titles.includes(row.title) || row.title.toLowerCase().includes(q);
    });
    // a chart the player has not played has no lead, so it goes last in both lead orders
    const value = (row: FriendScore) => (sort === "behind" ? -(lead(row) ?? Infinity) : sort === "ahead" ? (lead(row) ?? -Infinity) : row[sort]);
    return out.sort((a, b) => (value(a) === value(b) ? b.theirs - a.theirs : value(b) - value(a)));
  }, [read, query, titles, who, sort]);

  if (!friends?.length) {
    return (
      <section className="ledger">
        <div className="ledger-head">
          <Label>{t("title")}</Label>
        </div>
        <p className="hint">{friends ? t("none") : t("intro")}</p>
        <div className="btn-row">
          <button type="button" className="button" onClick={list} disabled={busy}>
            {busy ? t("reading") : t("list")}
          </button>
        </div>
        {error && <p className="hint" role="alert"><ErrorText message={error} /></p>}
      </section>
    );
  }
  return (
    <>
      <div className="filters">
        {/* the button that was pressed to get here is gone, so the keyboard's place moves to the first thing it brought */}
        <select autoFocus value={friend} onChange={(e) => setFriend(e.target.value)} aria-label={t("friend")}>
          {friends.map((f) => (
            <option key={f.idx} value={f.idx}>
              {f.favorite ? "★ " : ""}{f.name} · {num(f.rating)}
            </option>
          ))}
        </select>
        <select value={level} onChange={(e) => {
            setLevel(e.target.value);
            // DX NET hands over one level or one difficulty at a time, so with no level there has to be a difficulty
            if (!e.target.value && !diff) setDiff("master");
          }} aria-label={n("level")}>
          <option value="">{t("anyLevel")}</option>
          {LEVELS.map((l) => (
            <option key={l} value={l}>{l}</option>
          ))}
        </select>
        <select value={diff} onChange={(e) => setDiff(e.target.value)} aria-label={n("difficulty")}>
          {level && <option value="">{t("anyDiff")}</option>}
          {DIFFS.map((d) => (
            <option key={d} value={d}>{d === "remaster" ? "Re:MASTER" : d.toUpperCase()}</option>
          ))}
        </select>
        <button type="button" className="button" onClick={scores} disabled={busy}>
          {busy ? t("reading") : t("show")}
        </button>
      </div>
      {error && <p className="hint" role="alert"><ErrorText message={error} /></p>}
      {read && (
        <div className="filters">
          <input className="search" type="text" role="searchbox" placeholder={t("search")} aria-label={t("search")} value={query} onChange={(e) => setQuery(e.target.value)} />
          <select value={who} onChange={(e) => setWho(e.target.value as typeof who)} aria-label={t("compare")}>
            {WHO.map((w) => (
              <option key={w} value={w}>{t(`who.${w}`)}</option>
            ))}
          </select>
          <select value={sort} onChange={(e) => setSort(e.target.value as typeof sort)} aria-label={t("sort")}>
            {SORTS.map((s) => (
              <option key={s} value={s}>{t(`sorts.${s}`)}</option>
            ))}
          </select>
        </div>
      )}
      {/* on the page before there is anything in it: a screen reader reads out a change to a status, not one that arrives with its words */}
      <div role="status">
        {read && (
          <div className="ledger-head">
            <Label info={t("info")}>{t("count", { name: read.name, shown: num(filtered.length), all: num(read.scores.length) })}</Label>
            <span className="mono hint">{t("notKept")}</span>
          </div>
        )}
      </div>
      {read && (
        <>
          {filtered.length === 0 ? (
            <Empty>{searchError ? look("searchFailed", { why: searchError }) : t("noMatch")}</Empty>
          ) : (
            <div className="scroll">
              <table className="tbl">
                <thead>
                  <tr>
                    <th className="c-title-h" colSpan={2}>{c("chart")}</th>
                    <th className="c-num">{t("theirs")}</th>
                    <th>{c("rank")}</th>
                    <th>{c("lamp")}</th>
                    <th className="c-num">{c("rating")}</th>
                    <th className="c-num">{t("yours")}</th>
                    <th className="c-num">{t("lead")}</th>
                  </tr>
                </thead>
                <tbody>
                  {filtered.slice(0, shown).map((row, i) => {
                    const ahead = lead(row);
                    return (
                      <tr key={`${row.title}|${row.chart_type}|${row.difficulty}|${i}`}>
                        <td className="c-jacket"><Jacket cover={row.cover} size={32} /></td>
                        <td className="c-title">
                          <TitleLink title={row.title} type={row.chart_type} difficulty={row.difficulty} onOpen={onOpen} />
                          <Chip difficulty={row.difficulty} level={row.level} constant={row.constant} type={row.chart_type} />
                        </td>
                        <td className="c-num mono strong" data-l={t("theirs")}>{pct(row.theirs, 4)}</td>
                        <td className="mono" data-l={c("rank")}><Rank value={row.rank} /></td>
                        <td data-l={c("lamp")}><Lamp fc={row.fc} fs={row.fs} /></td>
                        <td className="c-num mono" data-l={c("rating")}>{row.rating || "—"}</td>
                        <td className="c-num mono" data-l={t("yours")}>{pct(row.mine, 4)}</td>
                        <td className="c-num mono" data-l={t("lead")}>{ahead === null ? "—" : `${ahead >= TIE ? "+" : ""}${ahead.toFixed(4)}`}</td>
                      </tr>
                    );
                  })}
                </tbody>
              </table>
            </div>
          )}
          {filtered.length > shown && (
            <div className="more">
              <button type="button" className="button ghost" onClick={() => setShown(shown + 200)}>
                {t("more", { n: Math.min(200, filtered.length - shown) })}
              </button>
            </div>
          )}
        </>
      )}
    </>
  );
}
