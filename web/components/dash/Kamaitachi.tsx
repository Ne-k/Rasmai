"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { Support } from "@/components/Support";
import { ApiError, getJSON, postJSON, type Overview, type Source, type SourceCharts } from "./api";
import { Chip, Jacket, Label, LoadError, num, pct, when } from "./bits";
import "./kamaitachi.css";

const CONNECT = "/auth/kamaitachi/";

/** Connects Kamaitachi for an account with no maimai DX NET sign-in to read, or whose sign-in has expired:
 * its scores are what the account shows from then on. */
export function LinkKamaitachi() {
  const t = useTranslations("kamaitachi");
  return (
    <div className="kamai-link">
      <div className="btn-row">
        <a className="button" href={CONNECT}>
          {t("connect")}
        </a>
      </div>
      <p className="hint">{t("linkHint")}</p>
    </div>
  );
}

/** The scores behind one source, read when it is first opened, for somebody working out where they were made. */
function SourceScores({ server }: { server: string }) {
  const t = useTranslations("kamaitachi");
  const c = useTranslations("cols");
  const d = useTranslations("dash");
  const [found, setFound] = useState<SourceCharts | null>(null);
  const [error, setError] = useState("");
  const load = () => {
    setError("");
    getJSON<SourceCharts>(`/api/me/source?server=${encodeURIComponent(server)}`)
      .then(setFound)
      .catch((e: Error) => setError(e.message));
  };
  return (
    <details className="kamai-charts" onToggle={(e) => e.currentTarget.open && !found && load()}>
      <summary>{t("sourceShow", { server })}</summary>
      <p className="hint">{t("sourceHelp")}</p>
      {error ? (
        <LoadError what={server} message={error} onRetry={load} />
      ) : !found ? (
        <p className="hint" role="status">{d("loading")}</p>
      ) : (
        <div className="kamai-scroll" tabIndex={0} role="region" aria-label={server}>
          <table className="tbl compact">
            <thead>
              <tr>
                <th aria-label={c("jacket")} />
                <th>{c("chart")}</th>
                <th className="c-num">{c("achievement")}</th>
                <th className="c-num">{t("sourceOfficial")}</th>
                <th>{t("sourcePlayed")}</th>
              </tr>
            </thead>
            <tbody>
              {found.charts.map((s) => (
                <tr key={`${s.title}|${s.type}|${s.difficulty}|${s.cover}`}>
                  <td className="c-jacket">
                    <Jacket cover={s.cover} size={32} />
                  </td>
                  <td className="c-title">
                    <span className="title">{s.title}</span>
                    <Chip difficulty={s.difficulty} level={s.level} type={s.type} />
                  </td>
                  <td className="c-num mono strong" data-l={c("achievement")}>{pct(s.achievement, 4)}</td>
                  <td className="c-num mono kamai-other" data-l={t("sourceOfficial")}>{pct(s.official, 4)}</td>
                  <td className="kamai-when" data-l={t("sourcePlayed")}>{s.playedAt ? when(s.playedAt) : t("sourceNoTime")}</td>
                </tr>
              ))}
            </tbody>
          </table>
          {found.total > found.charts.length && <p className="hint">{t("sourceLatest", { n: num(found.charts.length), total: num(found.total) })}</p>}
        </div>
      )}
    </details>
  );
}

/** Moves scores to and from Kamaitachi: a file to upload there, and a connected account's scores to read in here.
 * A connected account is followed from then on: every refresh reads it again, until the person stops it. */
export function Kamaitachi({ me }: { me: Overview }) {
  const t = useTranslations("kamaitachi");
  const [following, setFollowing] = useState(me.kamaitachi ?? "");
  const [error, setError] = useState("");
  const [answered, setAnswered] = useState<Source[] | null>(null);
  // the official names just ticked, shown while the bot saves them
  const [picking, setPicking] = useState<string[] | null>(null);
  // what reads maimai DX NET is always official and a Mythos profile linked here never is, so there is nothing to ask about either
  const sources = (answered ?? me.sources ?? []).filter((s) => !s.fixed);
  // a profile followed by its name, from before Kamaitachi's sign-in was used: read without a key until connected again
  const byName = Boolean(following) && !me.kamaitachiKeyed;
  const name = { name: following, b: (c: React.ReactNode) => <b>{c}</b> };

  const stop = () => {
    setError("");
    postJSON("/api/me/kamaitachi/unfollow")
      .then(() => setFollowing(""))
      // a signed-out answer is the page's to handle
      .catch((e: Error) => setError(e instanceof ApiError && e.status === 401 ? "" : e.message));
  };

  const pickOfficial = (server: string, official: boolean) => {
    const names = sources.filter((s) => (s.server === server ? official : s.official)).map((s) => s.server);
    setError("");
    setPicking(names);
    postJSON<{ sources: Source[] }>("/api/me/kamaitachi/sources", { official: names })
      .then((answer) => {
        setAnswered(answer.sources);
        // which scores count has changed, so every number on the dashboard is read again, as after an import
        window.location.reload();
      })
      .catch((e: Error) => {
        setPicking(null);
        setError(e instanceof ApiError && e.status === 401 ? "" : e.message);
      });
  };

  return (
    <section className="ledger kamai">
      <div className="ledger-head">
        <Label info={t("info")}>{t("title")}</Label>
      </div>

      <h3 className="kamai-sub">{t("toSub")}</h3>
      <div className="btn-row">
        <a className="button ghost" href="/api/me/kamaitachi" download>
          {t("download")}
        </a>
      </div>
      <p className="hint">{t("downloadHint")}</p>

      <h3 className="kamai-sub">{t("fromSub")}</h3>
      {following && !byName && (
        <p className="kamai-state">
          <span>{t.rich("following", name)}</span>
          <span className="ok-badge">{t("linkedBadge")}</span>
        </p>
      )}
      {byName && (
        <p className="notice kamai-old">
          <span>{t.rich("byName", name)}</span>
        </p>
      )}
      <div className="btn-row">
        <a className={following && !byName ? "button ghost" : "button"} href={CONNECT}>
          {t(following ? "reconnect" : "connect")}
        </a>
        {/* only beside a maimai sign-in: with none, the profile is all the account has to read */}
        {following && me.maimai && (
          <button type="button" className="linkish" onClick={stop}>
            {t("stop")}
          </button>
        )}
      </div>
      {!byName && <p className="hint">{t(following ? "followingHint" : "connectHint")}</p>}

      {sources.length > 0 && (
        <fieldset className="kamai-sources" disabled={picking !== null}>
          <legend>
            <h3 className="kamai-sub">{t("sourcesSub")}</h3>
          </legend>
          <p className="hint">{t("sourcesHint")}</p>
          <ul className="share-toggles">
            {sources.map((source) => (
              <li key={source.server}>
                <label>
                  <input
                    type="checkbox"
                    checked={picking ? picking.includes(source.server) : source.official}
                    onChange={(e) => pickOfficial(source.server, e.target.checked)}
                  />
                  <span>
                    <b>{source.server}</b>
                    <span className="dim">{t("sourceCharts", { n: source.charts })}</span>
                  </span>
                </label>
                {source.charts > 0 && <SourceScores server={source.server} />}
              </li>
            ))}
          </ul>
        </fieldset>
      )}

      <div className="kamai-result" aria-live="polite">
        {error && <p className="hint bad">{error}</p>}
        {error && <Support />}
      </div>
    </section>
  );
}
