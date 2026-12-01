"use client";

import { useRef, useState } from "react";
import { InstallHint } from "@/components/Pwa";
import { Support } from "@/components/Support";
import { NOTE_SPEED, TOUCH_SPEED } from "@/lib/chart/rules.mjs";
import { isWebId } from "@/lib/ids";
import { useTranslations } from "next-intl";
import { postJSON, type Favorites as FavoritesState, type Overview, type RefreshStatus } from "./api";
import { Ago, Label, when } from "./bits";
import { Beta } from "./Beta";
import { Favorites } from "./Favorites";
import { LinkMaimai, SignIns } from "./Identity";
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

export function Account({ me, refresh, onRefresh, onFavorites }: { me: Overview; refresh: RefreshStatus | null; onRefresh: (s: RefreshStatus) => void; onFavorites: (f: FavoritesState) => void }) {
  const t = useTranslations("accountTab");
  const acct = useTranslations("account");
  const kamai = useTranslations("kamaitachi");
  const share = useTranslations("sharing");
  const fav = useTranslations("favorites");
  const tests = useTranslations("beta");
  const common = useTranslations("common");
  const [busy, setBusy] = useState(false);
  const [confirm, setConfirm] = useState(false);
  const [note, setNote] = useState("");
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
    setBusy(true);
    postJSON<RefreshStatus>("/api/me/refresh")
      .then((s) => onRefresh(s))
      .catch((e: Error) => setNote(e.message))
      .finally(() => setBusy(false));
  };
  const unlink = () => {
    setBusy(true);
    postJSON("/api/me/unlink", { maimaiOnly: true })
      .then(() => window.location.reload())
      .catch((e: Error) => setNote(e.message))
      .finally(() => setBusy(false));
  };
  const picker = useRef<HTMLInputElement>(null);
  const importFile = (file: File | undefined) => {
    if (!file) return;
    setBusy(true);
    file
      .text()
      .then((text) => postJSON<{ bests: number; plays: number; ratingPoints: number; playCounts: number }>("/api/me/import", JSON.parse(text)))
      .then((r) => {
        setNote(t("imported", { plays: r.plays, bests: r.bests, points: r.ratingPoints, counts: r.playCounts }));
        setTimeout(() => window.location.reload(), 1500);
      })
      .catch((e: Error) => setNote(e instanceof SyntaxError ? t("notJson") : e.message))
      .finally(() => {
        setBusy(false);
        if (picker.current) picker.current.value = "";
      });
  };
  const s = me.settings ?? {};
  // the option IDs the bot stores and both chart renderers index, shown the way the game shows them
  const [speeds, setSpeeds] = useState({ note_speed: Number(s.note_speed ?? 550), touch_speed: Number(s.touch_speed ?? 350) });
  const saveSpeed = (key: keyof typeof speeds, value: number) => {
    const before = speeds;
    setSpeeds({ ...speeds, [key]: value });
    postJSON("/api/me/settings", { [key]: value }).catch((e: Error) => {
      setSpeeds(before);
      setNote(e.message);
    });
  };
  const speedSelect = (key: keyof typeof speeds, table: number[]) => (
    <select value={speeds[key]} onChange={(e) => saveSpeed(key, Number(e.target.value))} aria-label={t(key === "note_speed" ? "noteSpeed" : "touchSpeed")}>
      {table.map((id, i) => (
        <option key={id} value={id}>{i === table.length - 1 ? "Sonic" : (1 + i * 0.25).toFixed(2)}</option>
      ))}
    </select>
  );
  const label = (v: unknown, map: "layouts" | "challenges" | "any") => (t.has(`${map}.${String(v)}` as never) ? t(`${map}.${String(v)}` as never) : String(v));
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
          <button type="button" className="button" onClick={start} disabled={busy || Boolean(refresh?.running)}>
            {refresh?.running ? t("refreshing") : t("refresh")}
          </button>
          <a className="button ghost" href="/api/me/export">
            {t("download")}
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
        {note && <p className="hint">{note}</p>}
        <p className="hint">{t(me.maimai === false && me.kamaitachi ? "takesKamai" : "takes")}</p>
        <p className="hint">{t("importHint")}</p>
        <InstallHint />
      </section>
      {me.maimai === false && (
        <section className="ledger">
          <div className="ledger-head">
            <Label>{acct("linkMaimai")}</Label>
          </div>
          <p className="hint">{acct("kamaiUpgrade")}</p>
          <LinkMaimai kamaitachi={false} />
        </section>
      )}
      {!isWebId(me.user.id) && (
        <section className="ledger">
          <div className="ledger-head">
            <Label info={t("settingsInfo")}>{t("settings")}</Label>
          </div>
          <dl className="facts">
            <dt>{t("layout")}</dt>
            <dd>{label(s.layout, "layouts")}</dd>
            <dt>{t("targets")}</dt>
            <dd>{label(s.challenge, "challenges")}</dd>
            <dt>{t("newDifficulty")}</dt>
            <dd>{label(s.new_difficulty, "any")}</dd>
            <dt>{t("compare")}</dt>
            <dd>{s.compare ? t("on") : t("off")}</dd>
            <dt>{t("leaderboard")}</dt>
            <dd>{s.leaderboard ? t("on") : t("off")}</dd>
            <dt>{t("history")}</dt>
            <dd>{s.history ? t("on") : t("off")}</dd>
            <dt>{t("notify")}</dt>
            <dd>{s.notify ? t("on") : t("off")}</dd>
          </dl>
          <p className="hint">{t.rich("change", { code: (c) => <code>{c}</code> })}</p>
        </section>
      )}

      <section className="ledger">
        <div className="ledger-head">
          <Label info={t("speedsInfo")}>{t("speeds")}</Label>
        </div>
        <dl className="facts">
          <dt>{t("noteSpeed")}</dt>
          <dd>{speedSelect("note_speed", NOTE_SPEED)}</dd>
          <dt>{t("touchSpeed")}</dt>
          <dd>{speedSelect("touch_speed", TOUCH_SPEED)}</dd>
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
          <Sharing state={sharing} onChange={setSharing} />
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

      <Fold title={t("unlink")}>
        <section className="ledger">
          <div className="ledger-head">
            <Label>{t("unlink")}</Label>
          </div>
          <p className="hint">{t("unlinkHint")}</p>
          {confirm ? (
            <div className="btn-row">
              <button type="button" className="button pink" onClick={unlink} disabled={busy}>
                {t("unlinkYes")}
              </button>
              <button type="button" className="button ghost" onClick={() => setConfirm(false)}>
                {t("keep")}
              </button>
            </div>
          ) : (
            <button type="button" className="button ghost" onClick={() => setConfirm(true)}>
              {t("unlinkAsk")}
            </button>
          )}
        </section>
      </Fold>
    </div>
  );
}
