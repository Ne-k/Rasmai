"use client";

import { useRef, useState } from "react";
import { InstallHint } from "@/components/Pwa";
import { Support } from "@/components/Support";
import { NOTE_SPEED, TOUCH_SPEED } from "@/lib/chart/rules.mjs";
import { isWebId } from "@/lib/ids";
import { useTranslations } from "next-intl";
import { postJSON, type Favorites as FavoritesState, type Overview, type RefreshStatus } from "./api";
import { ErrorText, Ago, Label, when } from "./bits";
import { Beta } from "./Beta";
import { Favorites } from "./Favorites";
import { DIFFS } from "./NewCharts";
import { DeleteAccount, LinkMaimai, RemoveSources, SignIns } from "./Identity";
import { Kamaitachi } from "./Kamaitachi";
import { Sharing } from "./Sharing";

/** A section that opens on demand, so the tab shows what is there without showing all of it. Closed, the row to press is its
 * heading; open, the section's own heading says it, with its note, and the row is only the way to close it again. */
function Fold({ title, open, children }: { title: string; open?: boolean; children: React.ReactNode }) {
  return (
    <details className="fold" open={open}>
      <summary>
        <span>{title}</span>
      </summary>
      {children}
    </details>
  );
}

export function Account({ me, refresh, starting, startError, onRefresh, onFavorites, onSettings }: { me: Overview; refresh: RefreshStatus | null; starting: boolean; startError: string; onRefresh: () => void; onFavorites: (f: FavoritesState) => void; onSettings: (s: Overview["settings"]) => void }) {
  const t = useTranslations("accountTab");
  const acct = useTranslations("account");
  const kamai = useTranslations("kamaitachi");
  const share = useTranslations("sharing");
  const fav = useTranslations("favorites");
  const tests = useTranslations("beta");
  const common = useTranslations("common");
  const newTab = useTranslations("newTab");
  const [importing, setImporting] = useState(false);
  const busy = importing || starting;
  const [note, setNote] = useState("");
  const said = note || (importing ? "" : startError);
  // what came of the last setting changed, said in that setting's own row
  const [told, setTold] = useState({ key: "", words: "" });
  // the same shape the bot sends, for the moment before it has said anything
  const [sharing, setSharing] = useState(me.sharing ?? {
    on: false, url: "",
    sections: { best50: true, traits: false, recent: false, areas: false },
    card: { on: true, chart: true, gain: true, charts: true, plays: false },
    embed: { region: true, charts: true },
    colour: "#ff3d8f", colours: ["#ff3d8f"],
    visual: "curve", visuals: [{ key: "curve", needs: "", ready: true }],
  });
  const [beta, setBeta] = useState(me.beta ?? { on: {}, features: [] });
  const start = () => {
    setNote("");
    onRefresh();
  };

  const picker = useRef<HTMLInputElement>(null);
  const importFile = (file: File | undefined) => {
    if (!file) return;
    setImporting(true);
    setNote("");
    file
      .text()
      .then((text) => postJSON<{ bests: number; plays: number; ratingPoints: number; playCounts: number }>("/api/me/import", JSON.parse(text)))
      .then((r) => {
        setNote(t("imported", { plays: r.plays, bests: r.bests, points: r.ratingPoints, counts: r.playCounts }));
        setTimeout(() => window.location.reload(), 1500);
      })
      .catch((e: Error) => setNote(e instanceof SyntaxError ? t("notJson") : e.message))
      .finally(() => {
        setImporting(false);
        if (picker.current) picker.current.value = "";
      });
  };
  const [s, setS] = useState(me.settings ?? {});
  const save = (key: string, value: string | number | boolean) => {
    const before = s[key];
    setS((now) => ({ ...now, [key]: value }));
    setTold({ key, words: "" });
    postJSON<NonNullable<Overview["settings"]>>("/api/me/settings", { [key]: value })
      .then((saved) => {
        onSettings(saved);
        setTold({ key, words: t("saved") });
      })
      .catch((e: Error) => {
        setS((now) => ({ ...now, [key]: before }));
        setTold({ key, words: e.message });
      });
  };
  const outcome = (key: string) => <small role="status">{told.key === key && told.words && <ErrorText message={told.words} />}</small>;
  // the option IDs the bot stores and both chart renderers index, shown the way the game shows them
  const speedSelect = (key: "note_speed" | "touch_speed", table: number[], normal: number) => (
    <select value={Number(s[key] ?? normal)} onChange={(e) => save(key, Number(e.target.value))} aria-label={t(key === "note_speed" ? "noteSpeed" : "touchSpeed")}>
      {table.map((id, i) => (
        <option key={id} value={id}>{i === table.length - 1 ? "Sonic" : (1 + i * 0.25).toFixed(2)}</option>
      ))}
    </select>
  );
  const choice = (key: string, name: string, options: [string, string][]) => (
    <>
      <dt>{name}{outcome(key)}</dt>
      <dd>
        <select value={String(s[key])} onChange={(e) => save(key, e.target.value)} aria-label={name}>
          {options.map(([value, words]) => <option key={value} value={value}>{words}</option>)}
        </select>
      </dd>
    </>
  );
  const flip = (key: string, name: string, hint: string) => (
    <>
      <dt>
        <label htmlFor={`set-${key}`}>{name}</label>
        <small id={`set-${key}-hint`}>{hint}</small>
        {outcome(key)}
      </dt>
      <dd>
        <input id={`set-${key}`} type="checkbox" checked={Boolean(s[key])} disabled={key === "notify" && !s.history && !s.notify} aria-describedby={`set-${key}-hint`} onChange={(e) => save(key, e.target.checked)} />
      </dd>
    </>
  );
  return (
    <div className="two-up">
      <section className="ledger">
        <div className="ledger-head">
          <Label info={t("accountInfo")}>{t("account")}</Label>
        </div>
        <dl className="facts">
          <dt>{t("player")}</dt>
          <dd>{me.profile?.name}</dd>
          <dt>{t("region")}</dt>
          <dd className="mono">{me.region?.toUpperCase()}</dd>
          <dt>{t("lastRead")}</dt>
          <dd className="mono">{when(me.profile?.updatedAt)}</dd>
          <dt>{t("historyPoints")}</dt>
          <dd className="mono">{me.history?.length ?? 0}</dd>
        </dl>
        <div className="btn-row">
          {/* with no sign-in and no profile there is nothing to read the scores from again */}
          <button type="button" className="button" onClick={start} disabled={busy || Boolean(refresh?.running) || (me.maimai === false && !me.kamaitachi)}>
            {refresh?.running ? t("refreshing") : t("refresh")}
          </button>
          <a className="button ghost" href="/api/me/export">
            {t("download")}
          </a>
          <a className="button ghost" href="/api/me/aquanet" download>
            {t("downloadAqua")}
          </a>
          <button type="button" className="button ghost" onClick={() => picker.current?.click()} disabled={busy}>
            {t("import")}
          </button>
          <input ref={picker} type="file" accept="application/json,.json" hidden onChange={(e) => importFile(e.target.files?.[0])} />
        </div>
        {refresh?.stage === "failed" && (
          <>
            <p className="hint">{t("failed", { why: refresh.error ?? "" })}</p>
            <Support />
          </>
        )}
        {refresh?.stage === "done" && !refresh.running && (
          <p className="hint ok">
            {t("refreshed")}<Ago iso={refresh.finishedAt} />{common("period")}
          </p>
        )}
        <p className="hint" role="status">{said && <ErrorText message={said} />}</p>
        <p className="hint">{t(me.maimai !== false ? "takes" : me.kamaitachi ? "takesKamai" : "takesNone")}</p>
        <p className="hint">{t("importHint")}</p>
        <p className="hint">{t("aquaHint")}</p>
        <InstallHint />
      </section>
      {me.maimai === false && (
        <section className="ledger">
          <div className="ledger-head">
            <Label>{acct("linkMaimai")}</Label>
          </div>
          <p className="hint">{acct(me.kamaitachi ? "kamaiUpgrade" : "linkAgain")}</p>
          <LinkMaimai kamaitachi={false} />
        </section>
      )}
      {!isWebId(me.user.id) && (
        <section className="ledger">
          <div className="ledger-head">
            <Label info={t("settingsInfo")}>{t("settings")}</Label>
          </div>
          <dl className="facts">
            {choice("layout", t("layout"), (["both", "image", "embed"] as const).map((v) => [v, t(`layouts.${v}`)]))}
            {choice("challenge", t("targets"), (["easy", "balanced", "hard", "extreme"] as const).map((v) => [v, t(`challenges.${v}`)]))}
            {choice("new_difficulty", t("newDifficulty"), DIFFS.map((d) => [d.key, d.label || newTab("expertUp")]))}
            {flip("compare", t("compare"), t("compareHint"))}
            {flip("leaderboard", t("leaderboard"), t("leaderboardHint"))}
            {flip("history", t("history"), t("historyHint"))}
            {flip("notify", t("notify"), t(s.history ? "notifyHint" : "notifyNeeds"))}
          </dl>
        </section>
      )}

      <section className="ledger">
        <div className="ledger-head">
          <Label info={t("speedsInfo")}>{t("speeds")}</Label>
        </div>
        <dl className="facts">
          <dt>{t("noteSpeed")}{outcome("note_speed")}</dt>
          <dd>{speedSelect("note_speed", NOTE_SPEED, 550)}</dd>
          <dt>{t("touchSpeed")}{outcome("touch_speed")}</dt>
          <dd>{speedSelect("touch_speed", TOUCH_SPEED, 350)}</dd>
        </dl>
      </section>

      <Fold title={acct("signIns")}>
        <SignIns me={me} />
      </Fold>

      {/* open for a profile followed by name alone, so the prompt to connect again is in view */}
      <Fold title={kamai("title")} open={Boolean(me.kamaitachi) && !me.kamaitachiKeyed}>
        <Kamaitachi me={me} />
      </Fold>

      {me.sharing && (
        <Fold title={share("title")}>
          <Sharing state={sharing} onChange={setSharing} me={me} />
        </Fold>
      )}

      {/* turning it on needs a maimai sign-in; turning it off never does */}
      {me.favorites && (me.maimai || me.favorites.on) && (
        <Fold title={fav("title")}>
          <Favorites state={me.favorites} onChange={onFavorites} />
        </Fold>
      )}

      {beta.features.length > 0 && (
        <Fold title={tests("title")}>
          <Beta state={beta} onChange={setBeta} />
        </Fold>
      )}

      <Fold title={acct("removeFold")}>
        <RemoveSources me={me} />
        <DeleteAccount />
      </Fold>
    </div>
  );
}
