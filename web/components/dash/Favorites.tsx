"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { ApiError, postJSON, type Favorites as FavoritesState, type FavoritesAnswer } from "./api";
import { activeTag } from "@/lib/i18n/active";
import { Label } from "./bits";

const code = (c: React.ReactNode) => <code>{c}</code>;

/** What a press came back with, for the reader: the server's sentence, and the lists a save that went wrong leaves to check. */
type Said = { message: string; lost?: string[]; before?: string[] };

/** One press of a favorites button. This is the only place the dashboard reads or changes DX NET, and nothing calls it but a press. */
async function press(body: { action: "read" | "toggle" | "add" | "remove_added"; titles?: string[] }): Promise<[FavoritesAnswer | null, Said]> {
  try {
    const answer = await postJSON<FavoritesAnswer>("/api/me/favorites/change", body);
    return [answer, { message: answer.message, lost: answer.lost }];
  } catch (e) {
    const before = e instanceof ApiError && Array.isArray(e.body.before) ? e.body.before.map(String) : undefined;
    return [null, { message: (e as Error).message, before }];
  }
}

function Outcome({ said }: { said: Said }) {
  const t = useTranslations("favorites");
  const sep = useTranslations("list")("sep");
  return (
    <div role="status">
      <p className="hint">{said.message}</p>
      {said.lost && said.lost.length > 0 && <p className="hint">{t("lost", { titles: said.lost.join(sep) })}</p>}
      {said.before && <p className="hint">{said.before.length ? t("before", { titles: said.before.join(sep) }) : t("beforeNone")}</p>}
    </div>
  );
}

// DX NET holds 30 favorites and a save is all or none, so a longer list could never go in
const MOST_PICKS = 15;

/** On a song's page, tick the song or take back a tick Rasmai made; under a list of picks, tick the first of them in one save. */
export function FavoriteButton({ action, titles }: { action: "toggle" | "add"; titles: string[] }) {
  const t = useTranslations("favorites");
  const [busy, setBusy] = useState(false);
  const [said, setSaid] = useState<Said | null>(null);
  const wanted = action === "toggle" ? titles : [...new Set(titles)].slice(0, MOST_PICKS);
  const send = () => {
    setBusy(true);
    setSaid(null);
    press({ action, titles: wanted })
      .then(([, outcome]) => setSaid(outcome))
      .finally(() => setBusy(false));
  };
  return (
    <div className="btn-row">
      {/* off while a save is in flight, so a second click cannot send another */}
      <button type="button" className="button ghost" onClick={send} disabled={busy}>
        {busy ? t("working") : action === "toggle" ? t("toggle") : t("addPicks", { count: wanted.length })}
      </button>
      {said && <Outcome said={said} />}
    </div>
  );
}

/** The favorites agreement, given or taken back, and for someone who gave it, their favorites on DX NET when they ask to see them. */
export function Favorites({ state, onChange }: { state: FavoritesState; onChange: (next: FavoritesState) => void }) {
  const t = useTranslations("favorites");
  const [busy, setBusy] = useState(false);
  const [read, setRead] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [note, setNote] = useState("");
  // the list as DX NET showed it at the last press: held here only, and gone with the page
  const [list, setList] = useState<FavoritesAnswer | null>(null);
  const [said, setSaid] = useState<Said | null>(null);
  const [removing, setRemoving] = useState(false);

  const save = (on: boolean) => {
    setBusy(true);
    setNote("");
    // the wording's version goes with a yes, so the bot can refuse one given to wording that has since changed
    postJSON<FavoritesState>("/api/me/favorites", on ? { on, termsVersion: state.termsVersion } : { on })
      .then((next) => {
        onChange(next);
        setRead(false);
        setConfirm(false);
        setList(null);
        setSaid(null);
      })
      .catch((e: Error) => setNote(e instanceof ApiError && e.code === "terms_changed" ? t("changed") : e.message))
      .finally(() => setBusy(false));
  };

  const change = (action: "read" | "remove_added") => {
    setBusy(true);
    setSaid(null);
    press({ action })
      .then(([answer, outcome]) => {
        if (answer) {
          setList(answer);
          onChange({ ...state, added: answer.page.filter((song) => song.rasmai).length });
        }
        // a plain read says what it found in the list itself
        setSaid(answer && action === "read" ? null : outcome);
        setRemoving(false);
      })
      .finally(() => setBusy(false));
  };

  const turnOff = confirm ? (
    <>
      <p className="notice"><span>{t.rich("leaves", { code })}</span></p>
      <p className="hint">{t("offHint")}</p>
      <div className="btn-row">
        <button type="button" className="button pink" onClick={() => save(false)} disabled={busy}>
          {t("offYes")}
        </button>
        <button type="button" className="button ghost" onClick={() => setConfirm(false)}>
          {t("keep")}
        </button>
      </div>
    </>
  ) : (
    <button type="button" className="button ghost" onClick={() => setConfirm(true)}>
      {t("offAsk")}
    </button>
  );

  const remove = removing ? (
    <>
      <p className="notice"><span>{t("removeWarn", { count: state.added })}</span></p>
      <div className="btn-row">
        <button type="button" className="button pink" onClick={() => change("remove_added")} disabled={busy}>
          {t("removeYes")}
        </button>
        <button type="button" className="button ghost" onClick={() => setRemoving(false)}>
          {t("removeKeep")}
        </button>
      </div>
    </>
  ) : (
    <div className="btn-row">
      <button type="button" className="button ghost" onClick={() => setRemoving(true)} disabled={busy}>
        {t("removeAsk")}
      </button>
    </div>
  );

  return (
    <section className="ledger">
      <div className="ledger-head">
        <Label info={t("info")}>{t("title")}</Label>
        <span className={`mono hint${state.on ? " ok" : ""}`}>{state.on ? t("on") : t("off")}</span>
      </div>

      {state.on ? (
        <>
          <p className="hint">{t("since", { date: new Date(state.agreedAt).toLocaleDateString(activeTag(), { day: "numeric", month: "short", year: "numeric" }) })}</p>
          <p className="hint">{t("added", { count: state.added })}</p>
          <p className="hint">{t.rich("use", { code })}</p>
          <div className="btn-row">
            <button type="button" className="button" onClick={() => change("read")} disabled={busy}>
              {busy ? t("working") : t("show")}
            </button>
          </div>
          {list && (
            <>
              <p className="hint mono">{t("count", { count: list.count, limit: list.limit })} · {t("notKept")}</p>
              {list.page.length === 0 ? (
                <p className="hint">{t("none")}</p>
              ) : (
                <ul className="hint">
                  {list.page.map((song, i) => (
                    <li key={i}>
                      {song.title}
                      {song.rasmai && <span className="tag-b50">{t("byRasmai")}</span>}
                    </li>
                  ))}
                </ul>
              )}
            </>
          )}
          {state.added > 0 && remove}
          {said && <Outcome said={said} />}
          {turnOff}
        </>
      ) : (
        <>
          {state.stale && <p className="notice"><span>{t("stale")}</span></p>}
          <p className="hint">{t("intro")}</p>
          <p className="hint">{t("intro2")}</p>
          <p className="hint">{t.rich("read", { link: (c) => <a href="/privacy/favorites/" target="_blank" rel="noopener">{c}</a> })}</p>
          <ul className="share-toggles">
            <li>
              <label>
                <input type="checkbox" checked={read} disabled={busy} onChange={(e) => setRead(e.target.checked)} />
                <span>
                  <b>{t("agree")}</b>
                </span>
              </label>
            </li>
          </ul>
          <div className="btn-row">
            <button type="button" className="button" onClick={() => save(true)} disabled={busy || !read}>
              {t("turnOn")}
            </button>
          </div>
          {/* an agreement to old wording is still stored, so it can be taken back without agreeing again */}
          {state.stale && turnOff}
        </>
      )}

      {note && <p className="hint">{note}</p>}
    </section>
  );
}
