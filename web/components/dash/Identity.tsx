"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";
import { useLocale } from "@/components/I18n";
import { ProviderIcon } from "@/components/ProviderIcon";
import { isWebId } from "@/lib/ids";
import { postJSON, type Overview } from "./api";
import { ErrorText, Label } from "./bits";
import { LinkKamaitachi } from "./Kamaitachi";
import "./identity.css";

/** Asks the bot for the link that connects a maimai account, from the site rather than from a Discord command.
 * Each region is a button that starts linking at once; `guided` adds a line under each on how that region links.
 * `kamaitachi` adds the way in that needs no maimai sign-in, left out where the account already follows a profile. */
export function LinkMaimai({ guided = false, kamaitachi = true }: { guided?: boolean; kamaitachi?: boolean }) {
  const t = useTranslations("account");
  const locale = useLocale();
  // the region being opened, so only that button says so
  const [busy, setBusy] = useState("");
  const [note, setNote] = useState("");
  // the third way in: a connected Kamaitachi account's scores, for someone with no maimai DX NET sign-in to give, or whose sign-in has expired
  const [kamai, setKamai] = useState(false);
  const go = (chosen: string) => {
    setBusy(chosen);
    setNote("");
    postJSON<{ connectUrl?: string }>("/api/me/link-start", { region: chosen })
      .then((r) => {
        if (!r.connectUrl) throw new Error(t("linkFailed"));
        window.location.assign(r.connectUrl);
      })
      .catch((e: Error) => {
        setNote(e.message || t("linkFailed"));
        setBusy("");
      });
  };
  return (
    <div className="link-maimai">
      <div className={guided ? "region-pick" : "region-pick compact"} role="group" aria-label={guided ? t("region") : t("linkMaimai")}>
        {(["intl", "jp"] as const).map((r) => (
          // Japanese readers most likely play on the Japan version, so it is the highlighted one; nothing starts until they press it
          <button
            key={r}
            type="button"
            className={`region${r === "jp" && locale === "ja" ? " lit" : ""}${busy === r ? " busy" : ""}`}
            onClick={() => go(r)}
            disabled={Boolean(busy)}
          >
            <span className="region-dot" aria-hidden="true" />
            <span className="region-name">{!guided && busy === r ? t("linkOpening") : r === "intl" ? t("regionIntl") : t("regionJp")}</span>
            {guided && <span className="region-how">{busy === r ? t("linkOpening") : r === "intl" ? t("regionIntlHow") : t("regionJpHow")}</span>}
          </button>
        ))}
        {kamaitachi && (
          <button type="button" className={`region wide${kamai ? " lit" : ""}`} onClick={() => setKamai((open) => !open)} disabled={Boolean(busy)} aria-expanded={kamai}>
            <span className="region-dot" aria-hidden="true" />
            <span className="region-name">{t("regionKamai")}</span>
            {guided && <span className="region-how">{t("regionKamaiHow")}</span>}
          </button>
        )}
      </div>
      {kamaitachi && kamai && <LinkKamaitachi />}
      {note && <p className="hint bad">{note}</p>}
    </div>
  );
}

/** Which sign-ins reach this account, with a button to add the other. Linking goes through the same sign-in as the gate. */
export function SignIns({ me }: { me: Overview }) {
  const t = useTranslations("account");
  const ready = { discord: me.oauth, google: Boolean(me.google) };
  const has = (provider: "discord" | "google") => me.providers.includes(provider);
  const names = { discord: t("providerDiscord"), google: t("providerGoogle") };
  return (
    <section className="ledger">
      <div className="ledger-head">
        <Label info={t("signInsInfo")}>{t("signIns")}</Label>
      </div>
      <ul className="signin-rows">
        {(["discord", "google"] as const).map((provider) => (
          <li key={provider} className="signin-row">
            <span className={`signin-mark ${provider}`}>
              <ProviderIcon provider={provider} size={provider === "google" ? 16 : 17} />
            </span>
            <span className="signin-name">{names[provider]}</span>
            {has(provider) ? (
              <span className="ok-badge">{t("linked")}</span>
            ) : ready[provider] ? (
              <form method="post" action={`/auth/${provider}?link=1`}>
                <button type="submit" className="button ghost" aria-label={provider === "discord" ? t("linkDiscord") : t("linkGoogle")}>
                  {t("linkShort")}
                </button>
              </form>
            ) : (
              <span className="signin-off">{t("notLinked")}</span>
            )}
          </li>
        ))}
      </ul>
      {isWebId(me.user.id) && <p className="signin-note">{t("webOnlyHint")}</p>}
    </section>
  );
}

/** One row for each source the account has, with a button that removes it alone: its sign-in and the scores that came from it. */
export function RemoveSources({ me }: { me: Overview }) {
  const t = useTranslations("account");
  const [asking, setAsking] = useState("");
  // the row the question was closed on, whose button takes the focus back
  const [back, setBack] = useState("");
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  // the names the bot takes, with the name each is shown under
  const sources = [
    ...(me.maimai ? [["maimai", "maimai DX NET"]] : []),
    ...(me.kamaitachi ? [["Kamaitachi", "Kamaitachi"]] : []),
    ...(me.linkedServers ?? []).map((server) => [server, server]),
  ];
  if (!sources.length) return null;
  const remove = (source: string) => {
    setBusy(true);
    setError("");
    postJSON("/api/me/unlink", { source })
      .then(() => window.location.reload())
      .catch((e: Error) => {
        setError(e.message);
        setBusy(false);
      });
  };
  return (
    <section className="ledger">
      <div className="ledger-head">
        <Label>{t("removeFold")}</Label>
      </div>
      <p className="hint">{t("removeHint")}</p>
      {asking === "maimai" && (
        <p className="hint" role="status">
          {t.rich("removeMaimai", { link: (c) => <a className="linkish" href="/api/me/export">{c}</a> })}
        </p>
      )}
      {error && <p className="hint" role="alert"><ErrorText message={error} /></p>}
      <ul className="signin-rows">
        {sources.map(([source, name]) => (
          <li key={source} className="signin-row plain">
            <span className="signin-name">{name}</span>
            {asking === source ? (
              <span className="btn-row" role="group" aria-label={name}>
                <button type="button" className="button danger" onClick={() => remove(source)} disabled={busy}>
                  {t("removeYes", { name })}
                </button>
                <button type="button" className="linkish" autoFocus onClick={() => { setAsking(""); setBack(source); }}>
                  {t("keepIt")}
                </button>
              </span>
            ) : (
              <button type="button" className="button ghost" aria-label={`${t("removeAsk")} ${name}`} autoFocus={back === source} onClick={() => setAsking(source)} disabled={busy}>
                {t("removeAsk")}
              </button>
            )}
          </li>
        ))}
      </ul>
    </section>
  );
}

/** Deletes everything stored under this account, whatever is linked to it. */
export function DeleteAccount() {
  const t = useTranslations("account");
  const [confirm, setConfirm] = useState(false);
  const [back, setBack] = useState(false);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const remove = () => {
    setBusy(true);
    setError("");
    postJSON("/api/me/unlink")
      .then(() => {
        // the account is gone by now, so a sign-out that fails changes nothing
        postJSON("/auth/logout").catch(() => undefined).finally(() => window.location.assign("/"));
      })
      .catch((e: Error) => {
        setError(e.message);
        setBusy(false);
      });
  };
  return (
    <section className="acct-delete" aria-label={t("deleteTitle")}>
      {confirm ? (
        <div className="delete-confirm" role="group" aria-label={t("deleteTitle")}>
          <p className="hint">{t("deleteHint")}</p>
          {error && <p className="hint" role="alert"><ErrorText message={error} /></p>}
          <div className="btn-row">
            <button type="button" className="button danger" onClick={remove} disabled={busy}>
              {t("deleteYes")}
            </button>
            <button type="button" className="linkish" autoFocus onClick={() => { setConfirm(false); setBack(true); }}>
              {t("keepIt")}
            </button>
          </div>
        </div>
      ) : (
        <button type="button" className="linkish" autoFocus={back} onClick={() => setConfirm(true)}>
          {t("deleteAsk")}
        </button>
      )}
    </section>
  );
}
