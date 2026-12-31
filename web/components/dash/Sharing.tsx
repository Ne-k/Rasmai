"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { postJSON, type Overview, type Sharing as SharingState } from "./api";
import { Label } from "./bits";
import { EmbedCard } from "./EmbedCard";

const SECTIONS: (keyof SharingState["sections"])[] = ["best50", "traits", "recent", "areas"];

/** The public profile: a link anyone can open, carrying only the sections that are switched on. */
export function Sharing({ state, me, onChange }: { state: SharingState; me: Overview; onChange: (next: SharingState) => void }) {
  const t = useTranslations("sharing");
  const [busy, setBusy] = useState(false);
  const [customising, setCustomising] = useState(false);
  const [copied, setCopied] = useState(false);
  const [note, setNote] = useState("");
  // "back" once the question is turned down, so the button that asked it takes the focus again
  const [asking, setAsking] = useState<"" | "asked" | "back">("");

  const save = (body: Record<string, unknown>) => {
    setBusy(true);
    setNote("");
    postJSON<SharingState>("/api/me/sharing", body)
      .then(onChange)
      .catch((e: Error) => setNote(e.message || t("couldntSave")))
      .finally(() => setBusy(false));
  };

  const copy = () => {
    navigator.clipboard
      .writeText(state.url)
      .then(() => {
        setCopied(true);
        setTimeout(() => setCopied(false), 1600);
      })
      .catch(() => setNote(t("couldntCopy")));
  };

  return (
    <section className="ledger">
      <div className="ledger-head">
        <Label info={t("info")}>{t("title")}</Label>
        <span className={`mono hint${state.on ? " ok" : ""}`}>{state.on ? t("shared") : t("private")}</span>
      </div>

      <p className="hint">{t("intro")}</p>

      <div className="btn-row">
        <button type="button" className={state.on ? "button ghost" : "button"} onClick={() => save({ on: !state.on })} disabled={busy}>
          {state.on ? t("stop") : t("create")}
        </button>
        {state.on && asking !== "asked" && (
          <button type="button" className="button ghost" autoFocus={asking === "back"} onClick={() => setAsking("asked")} disabled={busy}>
            {t("newLink")}
          </button>
        )}
      </div>
      {state.on && asking === "asked" && (
        <>
          <p className="hint" role="alert">{t("breaks")}</p>
          <div className="btn-row">
            <button type="button" className="button danger" disabled={busy}
                    onClick={() => { setAsking("back"); save({ on: true, rotate: true }); }}>
              {t("newLinkYes")}
            </button>
            <button type="button" className="button ghost" autoFocus onClick={() => setAsking("back")}>
              {t("keepLink")}
            </button>
          </div>
        </>
      )}

      {state.on && state.url && (
        <div className="share-link">
          <code>{state.url}</code>
          <button type="button" className="button ghost" onClick={copy}>
            {copied ? t("copied") : t("copy")}
          </button>
        </div>
      )}

      {state.on && (
        <ul className="share-toggles">
          {SECTIONS.map((section) => (
            <li key={section}>
              <label>
                <input
                  type="checkbox"
                  checked={state.sections[section]}
                  disabled={busy}
                  onChange={(e) => save({ sections: { [section]: e.target.checked } })}
                />
                <span>
                  <b>{t(`sections.${section}.title`)}</b>
                  <span className="dim">{t(`sections.${section}.hint`)}</span>
                </span>
              </label>
            </li>
          ))}
        </ul>
      )}

      {state.on && (
        <div className="btn-row">
          <button type="button" className="button ghost" onClick={() => setCustomising(true)}>
            {t("customise")}
          </button>
        </div>
      )}
      {state.on && customising && (
        <EmbedCard state={state} me={me} note={note} onSave={save} busy={busy} onClose={() => setCustomising(false)} />
      )}

      <ul className="share-toggles">
        <li>
          <label>
            <input
              type="checkbox"
              checked={state.cohort !== false}
              disabled={busy}
              onChange={(e) => save({ cohort: e.target.checked })}
            />
            <span>
              <b>{t("cohort.title")}</b>
              <span className="dim">{t("cohort.hint")}</span>
            </span>
          </label>
        </li>
      </ul>

      {note && <p className="hint" role="alert">{note}</p>}
    </section>
  );
}
