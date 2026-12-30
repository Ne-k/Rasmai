import { useLocale, useTranslations } from "next-intl";
import type { Overview, ServerView } from "./api";
import { Ago } from "./bits";

/** Which scores the dashboard shows, the official ones or one private server's, and where those are read from. */
export function ServerSwitch({ me, options, at, view, reading, failed, onPick, onRead, onSources }: {
  me: Overview;
  options: string[];
  at: string;
  view: ServerView | null;
  reading: boolean;
  failed: string;
  onPick: (server: string) => void;
  onRead: () => void;
  onSources: () => void;
}) {
  const t = useTranslations("serverSwitch");
  const locale = useLocale();
  const from = [...(me.maimai ? ["maimai DX NET"] : []), ...(me.kamaitachi ? ["Kamaitachi"] : [])];
  return (
    <section className="server-bar" aria-label={t("label")}>
      {options.length > 1 && (
        <div className="subtabs" role="group" aria-label={t("label")}>
          {options.map((name) => (
            <button key={name} type="button" className={name === at ? "on" : ""} aria-pressed={name === at} onClick={() => onPick(name)}>
              {name || t("official")}
            </button>
          ))}
        </div>
      )}
      <p className="hint" aria-live="polite">
        {!at ? (
          <>
            {from.length > 0 && t("from", { names: new Intl.ListFormat(locale, { type: "conjunction" }).format(from) })}
            {me.sources?.some((s) => !s.fixed) && (
              <button type="button" className="linkish" onClick={onSources}>
                {t("choose")}
              </button>
            )}
          </>
        ) : failed ? (
          failed
        ) : reading ? (
          t("reading", { server: at })
        ) : view?.relink ? (
          t.rich("relink", { server: at, code: (c) => <code>{c}</code> })
        ) : view?.live ? (
          <Ago iso={view.readAt} prefix={t("read", { server: at })} />
        ) : view ? (
          t("through", { server: at })
        ) : null}
        {at && view?.readable && !reading && (
          <button type="button" className="linkish" onClick={onRead}>
            {t("again")}
          </button>
        )}
      </p>
    </section>
  );
}
