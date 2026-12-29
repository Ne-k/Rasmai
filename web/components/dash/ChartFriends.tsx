import { useState } from "react";
import { useTranslations } from "next-intl";
import { postJSON, type ChartFriends as Board, type FriendStanding } from "./api";
import { Empty, ErrorText, Label, Lamp, Rank, pct } from "./bits";

// scores are kept to four decimals, so anything closer than this is a tie
const TIE = 0.00005;
const best = (a: FriendStanding, b: FriendStanding) => b.score - a.score || Number(b.you) - Number(a.you);

/** The player's DX NET friends on one chart, ranked with the player among them. Each read is a live request to maimai DX NET for
 *  every friend, so it waits for a press and takes them a few at a time, favorites first. */
export function ChartFriends({ title, type, difficulty }: { title: string; type: string; difficulty: string }) {
  const t = useTranslations("chartFriends");
  const c = useTranslations("cols");
  const [board, setBoard] = useState<Board | null>(null);
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState("");
  const read = () => {
    setBusy(true);
    setError("");
    postJSON<Board>("/api/me/friends", { chart: { title, type, difficulty }, skip: board?.read ?? 0 })
      .then((more) =>
        setBoard((held) =>
          held
            ? { ...more, rows: [...held.rows, ...more.rows.filter((r) => !r.you || !held.rows.some((h) => h.you))].sort(best), without: [...held.without, ...more.without] }
            : more,
        ),
      )
      .catch((e: Error) => setError(e.message))
      .finally(() => setBusy(false));
  };
  const mine = board?.rows.find((r) => r.you)?.score ?? null;
  const left = board ? board.friends - board.read : 0;
  const gap = (row: FriendStanding) => {
    if (row.you || mine === null) return "—";
    const ahead = row.score - mine;
    return Math.abs(ahead) < TIE ? t("tied") : `${ahead > 0 ? "+" : ""}${ahead.toFixed(4)}`;
  };
  return (
    <section className="ledger">
      <div className="ledger-head">
        <Label info={t("info")}>{t("title")}</Label>
        {/* on the page before there is anything in it, so a screen reader reads out the change */}
        <span className="mono hint" role="status">{board ? t("read", { read: board.read, all: board.friends }) : ""}</span>
      </div>
      {!board && <p className="hint">{t("intro")}</p>}
      {board && board.rows.length === 0 && <Empty>{board.friends ? t("noScores") : t("noFriends")}</Empty>}
      {board && board.rows.length > 0 && (
        <table className="tbl compact keep rivals">
          <thead>
            <tr>
              <th className="c-num">#</th>
              <th className="c-who">{t("player")}</th>
              <th className="c-num">{c("achievement")}</th>
              <th className="c-rank">{c("rank")}</th>
              <th>{c("lamp")}</th>
              <th className="c-num">{t("gap")}</th>
            </tr>
          </thead>
          <tbody>
            {board.rows.map((row, i) => (
              <tr key={i} className={row.you ? "reach" : ""}>
                <td className="c-num mono">{i + 1}</td>
                <td className={row.you ? "c-who strong" : "c-who"}>
                  {row.favorite && <span title={t("favorite")} aria-label={t("favorite")} role="img">★ </span>}
                  {row.you ? t("you") : row.name}
                </td>
                <td className="c-num mono strong">{pct(row.score, 4)}</td>
                <td className="c-rank mono"><Rank value={row.rank} /></td>
                <td><Lamp fc={row.fc} fs={row.fs} /></td>
                <td className="c-num mono">{gap(row)}</td>
              </tr>
            ))}
          </tbody>
        </table>
      )}
      {board && board.rows.length > 0 && board.without.length > 0 && <p className="hint">{t("without", { who: board.without.join(t("sep")) })}</p>}
      {(!board || left > 0) && (
        <div className="btn-row">
          <button type="button" className="button ghost" onClick={read} disabled={busy}>
            {busy ? t("reading") : board ? t("more", { n: Math.min(10, left) }) : t("show")}
          </button>
        </div>
      )}
      {error && <p className="hint" role="alert"><ErrorText message={error} /></p>}
    </section>
  );
}
