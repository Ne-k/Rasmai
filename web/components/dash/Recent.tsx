"use client";

import { Fragment, useState } from "react";
import { useTranslations } from "next-intl";
import { useLocale } from "@/components/I18n";
import { activeTag } from "@/lib/i18n/active";
import { noteKind } from "@/lib/i18n/traits";
import { getJSON, type PlayDetail, type RecentPlay } from "./api";
import { Chip, Empty, ErrorText, Jacket, Label, Lamp, Rank, TitleLink, num, pct, type OpenChart } from "./bits";

const PAGE = 60;
const NOTE_ORDER = ["tap", "hold", "slide", "touch", "break"];
const JUDGES = ["critical", "perfect", "great", "good", "miss"] as const;

type Opened = PlayDetail | "loading" | { error: string };

/** One play's judgement page, laid out like the site's other panels; the judgement columns wear the colours maimai gives them. */
function Judgements({ detail, achievement }: { detail: PlayDetail; achievement: number | null }) {
  const t = useTranslations("recentTab");
  const locale = useLocale();
  const kinds = NOTE_ORDER.filter((k) => detail.notes[k]);
  const total = (j: (typeof JUDGES)[number]) => kinds.reduce((sum, k) => sum + detail.notes[k][j], 0);
  const lost = Object.entries(detail.lost)
    .filter(([, v]) => v >= 0.005)
    .sort((a, b) => b[1] - a[1]);
  const lostAll = lost.reduce((sum, [, v]) => sum + v, 0);
  const cell = (n: number, j: string) => (
    <td key={j} className={`c-num mono j-${j}${n === 0 ? " zero" : ""}`}>
      {num(n)}
    </td>
  );
  return (
    <div className="judge-panel">
      <div className="judge-head">
        <span className="label">
          <b>{t("judgements")}</b>
        </span>
        <span className="mono hint">
          {achievement !== null ? `${pct(achievement, 4)} · ` : ""}{t("fastLate", { fast: detail.fast, late: detail.late, combo: num(detail.combo), max: num(detail.max_combo) })}
          {detail.max_sync ? t("sync", { n: num(detail.sync), max: num(detail.max_sync) }) : ""}
        </span>
      </div>
      <div className="judge-scroll" role="region" aria-label={t("judgements")} tabIndex={0}>
        <table className="tbl compact judge keep">
          <thead>
            <tr>
              <th>{t("notes")}</th>
              {JUDGES.map((j) => (
                <th key={j} className={`c-num j-${j}`}>
                  {j}
                </th>
              ))}
              <th className="c-num">{t("lost")}</th>
            </tr>
          </thead>
          <tbody>
            {kinds.map((k) => (
              <tr key={k}>
                <td className="mono kind">{noteKind(k, locale)}</td>
                {JUDGES.map((j) => cell(detail.notes[k][j], j))}
                <td className={`c-num mono${(detail.lost[k] ?? 0) >= 0.005 ? " lost" : " zero"}`}>
                  {(detail.lost[k] ?? 0) >= 0.005 ? `−${detail.lost[k].toFixed(2)}%` : "·"}
                </td>
              </tr>
            ))}
            <tr className="total">
              <td className="mono kind">{t("all")}</td>
              {JUDGES.map((j) => cell(total(j), j))}
              <td className={`c-num mono${lostAll >= 0.005 ? " lost" : " zero"}`}>{lostAll >= 0.005 ? `−${lostAll.toFixed(2)}%` : "·"}</td>
            </tr>
          </tbody>
        </table>
      </div>
      {lost.length > 0 && (
        <div className="judge-lost">
          <span className="label">{t("pointsLost")}</span>
          {lost.map(([k, v]) => (
            <span key={k} className="lost-tag">
              {noteKind(k, locale)} <b>−{v.toFixed(2)}%</b>
            </span>
          ))}
        </div>
      )}
      {lost.length > 0 && (
        <p className="hint judge-tool">
          {t.rich("scoreDetails", {
            link: (c) => <a href="https://spiritsunite.github.io/maimai-score-details/" target="_blank" rel="noopener noreferrer">{c}</a>,
          })}
        </p>
      )}
    </div>
  );
}

/** A day as local noon, so no time zone moves its label onto the day before. */
const noon = (day: string) => new Date(`${day}T12:00:00`);

/** `onDaily` opens the setting that keeps every play, and is given only while that is off for someone it would work for. */
export function Recent({ plays, total, onOpen, onDaily }: { plays: RecentPlay[] | null; total: number; onOpen?: OpenChart; onDaily?: () => void }) {
  const t = useTranslations("recentTab");
  const c = useTranslations("cols");
  const d = useTranslations("dash");
  const [shown, setShown] = useState(PAGE);
  const [open, setOpen] = useState<Record<string, Opened>>({});
  const toggle = (idx: string) => {
    if (open[idx]) {
      setOpen(({ [idx]: _gone, ...rest }) => rest);
      return;
    }
    setOpen((o) => ({ ...o, [idx]: "loading" }));
    getJSON<PlayDetail>(`/api/me/play?idx=${encodeURIComponent(idx)}`)
      .then((d) => setOpen((o) => ({ ...o, [idx]: d })))
      .catch((e: Error) => setOpen((o) => ({ ...o, [idx]: { error: e.message || t("couldntLoad") } })));
  };
  if (!plays) return <Empty>{d("loading")}</Empty>;
  if (!plays.length)
    return (
      <Empty>{t.rich("none", { code: (c) => <code>{c}</code> })}</Empty>
    );
  const visible = plays.slice(0, shown);
  const days: [string, RecentPlay[]][] = [];
  for (const p of visible) {
    if (days.length && days[days.length - 1][0] === p.day) days[days.length - 1][1].push(p);
    else days.push([p.day, [p]]);
  }
  const oldest = plays[plays.length - 1];
  return (
    <>
      <p className="hint">
        {t("saved", { n: num(total), since: oldest ? noon(oldest.day).toLocaleDateString(activeTag(), { day: "numeric", month: "short", year: "numeric" }) : t("linking") })}
        {total > plays.length ? t("latest", { n: num(plays.length) }) : ""}{t("stay")}
        {onDaily && <>{" "}{t.rich("daily", { link: (c) => <button type="button" className="linkish" onClick={onDaily}>{c}</button> })}</>}
      </p>
      {days.map(([d, group]) => (
        <section className="ledger" key={d}>
          <div className="ledger-head">
            <Label>{noon(d).toLocaleDateString(activeTag(), { weekday: "short", day: "numeric", month: "short", year: "numeric" })}</Label>
            <span className="mono hint">
              {t("day", { n: group.length, bests: group.filter((p) => p.pb).length })}
            </span>
          </div>
          <table className="tbl compact recent">
            <thead>
              <tr>
                <th>{c("time")}</th>
                <th aria-label={c("jacket")} />
                <th>{c("chart")}</th>
                <th className="c-num">{c("achievement")}</th>
                <th>{c("lamp")}</th>
                <th className="c-num">{c("dx")}</th>
                <th className="c-num">{c("rating")}</th>
              </tr>
            </thead>
            <tbody>
              {group.map((p) => (
                <Fragment key={`${p.day}T${p.time}|${p.position}`}>
                <tr className={p.pb ? "pb" : ""}>
                  <td className="c-time" data-l={c("time")}>{p.time}</td>
                  <td className="c-jacket">
                    <Jacket cover={p.cover} size={32} />
                  </td>
                  <td className="c-title">
                    <TitleLink title={p.title} type={p.chart_type} difficulty={p.difficulty} onOpen={onOpen} />
                    <Chip difficulty={p.difficulty} level={p.level} constant={p.constant} type={p.chart_type} />
                    {p.pb && <span className="tag-b50">{t("newBest")}</span>}
                    {p.idx && (
                      <button type="button" className="judge-tag" aria-expanded={Boolean(open[p.idx])} onClick={() => toggle(p.idx!)}>
                        {t("judgements")}
                      </button>
                    )}
                  </td>
                  <td className="c-num mono strong" data-l={c("achievement")}>
                    {pct(p.achievement, 4)} <b><Rank value={p.rank} /></b>
                  </td>
                  <td data-l={c("lamp")}>
                    <Lamp fc={p.fc} fs={p.fs} />
                  </td>
                  <td className="c-num mono dim" data-l={c("dx")}>{p.dx ? (p.max_dx ? `${num(p.dx)} / ${num(p.max_dx)}` : num(p.dx)) : "—"}</td>
                  <td className="c-num mono" data-l={c("rating")}>{p.chart_rating || "—"}</td>
                </tr>
                {p.idx && open[p.idx] && (
                  <tr className="judge-row">
                    <td colSpan={7}>
                      {open[p.idx] === "loading" ? (
                        <div className="judge-panel judge-wait">
                          <span className="lamp" /> {t("loadingPlay")}
                        </div>
                      ) : "error" in (open[p.idx] as object) ? (
                        <div className="judge-panel judge-wait"><ErrorText message={(open[p.idx] as { error: string }).error} /></div>
                      ) : (
                        <Judgements detail={open[p.idx] as PlayDetail} achievement={p.achievement} />
                      )}
                    </td>
                  </tr>
                )}
                </Fragment>
              ))}
            </tbody>
          </table>
        </section>
      ))}
      {plays.length > shown && (
        <div className="more">
          <button type="button" className="button ghost" onClick={() => setShown(shown + PAGE)}>
            {t("more", { n: Math.min(PAGE, plays.length - shown) })}
          </button>
        </div>
      )}
    </>
  );
}
