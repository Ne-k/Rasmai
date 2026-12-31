"use client";

import { useState } from "react";
import { useTranslations } from "next-intl";

const MAX = 1000;
const MAX_CONTACT = 200;
const ASKS = ["liked", "annoyed", "wish"] as const;

type Answers = { liked: string; annoyed: string; wish: string; contact: string };
const EMPTY: Answers = { liked: "", annoyed: "", wish: "", contact: "" };

/** The feedback form: a rating that has to be given, and three open questions and a contact that are optional. */
export function FeedbackForm() {
  const t = useTranslations("feedback");
  const [rating, setRating] = useState(0);
  const [answers, setAnswers] = useState<Answers>(EMPTY);
  const [state, setState] = useState<"idle" | "sending" | "sent">("idle");
  const [error, setError] = useState("");

  const known = (code: string) => (t.has(`errors.${code}` as never) ? code : "generic");

  const send = async (event: React.FormEvent) => {
    event.preventDefault();
    if (!rating) {
      setError("needRating");
      return;
    }
    setState("sending");
    setError("");
    try {
      const response = await fetch("/api/feedback", {
        method: "POST",
        headers: { "Content-Type": "application/json" },
        body: JSON.stringify({ rating, ...answers }),
      });
      // Anubis answers with its own page when the check has run out since this one was opened
      const body = (await response.json().catch(() => (response.ok ? { error: "check_failed" } : {}))) as { ok?: boolean; error?: string };
      if (response.ok && body.ok) {
        setState("sent");
        return;
      }
      setError(known(String(body.error ?? "generic")));
    } catch {
      setError("generic");
    }
    setState("idle");
  };

  if (state === "sent") {
    return (
      <div className="fb fb-thanks" role="status">
        <h2>{t("thanksTitle")}</h2>
        <p>{t("thanks")}</p>
        <button
          type="button"
          className="button"
          onClick={() => {
            setRating(0);
            setAnswers(EMPTY);
            setState("idle");
          }}
        >
          {t("another")}
        </button>
      </div>
    );
  }

  return (
    <form className="fb" onSubmit={send} noValidate>
      <fieldset>
        <legend className="fb-q">{t("rateLabel")}</legend>
        <div className="fb-rates" role="radiogroup" aria-label={t("rateLabel")}>
          {[1, 2, 3, 4, 5].map((n) => (
            <label key={n} className="fb-rate">
              <input type="radio" name="rating" value={n} checked={rating === n} onChange={() => {
                  setRating(n);
                  setError("");        // the message that asked for a rating has been answered
                }}
              />
              <span>
                <b>{n}</b>
                {t(`rates.${n}` as never)}
              </span>
            </label>
          ))}
        </div>
      </fieldset>

      {ASKS.map((key) => (
        <div key={key}>
          <label className="fb-q" htmlFor={`fb-${key}`}>
            {t(`${key}Label` as never)}
          </label>
          <p className="fb-hint">{t(`${key}Hint` as never)}</p>
          <textarea
            id={`fb-${key}`}
            value={answers[key]}
            maxLength={MAX}
            onChange={(e) => setAnswers({ ...answers, [key]: e.target.value })}
          />
          <p className="fb-count" aria-hidden="true">
            {answers[key].length} / {MAX}
          </p>
        </div>
      ))}

      <div>
        <label className="fb-q" htmlFor="fb-contact">
          {t("contactLabel")}
        </label>
        <p className="fb-hint">{t("contactHint")}</p>
        <input id="fb-contact" type="text" value={answers.contact} maxLength={MAX_CONTACT} autoComplete="off" onChange={(e) => setAnswers({ ...answers, contact: e.target.value })} />
      </div>

      {error ? (
        <p className="fb-error" role="alert">
          {t(`errors.${error}` as never)}
        </p>
      ) : null}
      <div className="btn-row">
        <button type="submit" className="button pink" disabled={state === "sending"}>
          {state === "sending" ? t("sending") : t("send")}
        </button>
        <span className="fb-hint">{t("anon")}</span>
      </div>
    </form>
  );
}
