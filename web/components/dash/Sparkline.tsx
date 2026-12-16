import { useEffect, useRef, useState } from "react";
import { useTranslations } from "next-intl";
import type { HistoryPoint } from "./api";
import { day } from "./bits";
import { daily } from "./daily";

/** Rating over time, a point a day so the line is spaced by time and not by how often the scores were read. The drawing is
 *  sized to the box it sits in, so the labels stay readable on a phone. */
export function Sparkline({ points }: { points: HistoryPoint[] }) {
  const t = useTranslations("graphs");
  const box = useRef<HTMLDivElement>(null);
  const [width, setWidth] = useState(640);
  useEffect(() => {
    const el = box.current;
    if (!el || typeof ResizeObserver === "undefined") return;
    const watch = new ResizeObserver((entries) => {
      const w = Math.round(entries[0]?.contentRect.width ?? 0);
      if (w > 0) setWidth(Math.max(240, w));
    });
    watch.observe(el);
    return () => watch.disconnect();
  }, []);

  const days = daily(points.map((p) => ({ at: p.recordedAt, rating: p.rating })));
  const values = days.map((d) => d.rating);
  // the day as local noon, so no time zone moves its label onto the day before
  const label = (i: number) => day(`${days[i].at}T12:00:00`);
  if (days.length < 2) {
    return (
      <div className="spark one" ref={box}>
        <span className="label">{t("ratingOverTime")}</span>
        <p>
          {days.length ? t("oneRating", { n: values[0] }) : t("noRating")}
          {t("eachRefresh")}
        </p>
      </div>
    );
  }
  const W = width;
  const H = width < 480 ? 130 : 150;
  const padX = 8;
  const padTop = 14;
  const padBottom = 22;
  const min = Math.min(...values);
  const max = Math.max(...values);
  const span = Math.max(max - min, 10);
  const lo = min - span * 0.15;
  const hi = max + span * 0.15;
  const x = (i: number) => padX + (i * (W - padX * 2)) / (days.length - 1);
  const y = (v: number) => padTop + ((hi - v) / (hi - lo)) * (H - padTop - padBottom);
  const path = values.map((v, i) => `${i ? "L" : "M"}${x(i).toFixed(1)} ${y(v).toFixed(1)}`).join(" ");
  const last = days.length - 1;
  // the first and last day, and evenly between them as many more as the width has room for
  const ticks = Math.min(days.length, W < 480 ? 3 : 6);
  const marks = [...new Set(Array.from({ length: ticks }, (_, k) => Math.round((k * last) / (ticks - 1))))];
  const gain = values[last] - values[0];
  return (
    <div className="spark" ref={box}>
      <div className="spark-head">
        <span className="label">{t("ratingOverTime")}</span>
        <span className={`delta ${gain >= 0 ? "up" : "down"}`}>
          {t("since", { gain: `${gain >= 0 ? "+" : ""}${gain}`, when: label(0) })}
        </span>
      </div>
      <svg viewBox={`0 0 ${W} ${H}`} width={W} height={H} role="img" aria-label={t("ratingLabel")}>
        <line className="grid" x1={padX} x2={W - padX} y1={y(max)} y2={y(max)} />
        <line className="grid" x1={padX} x2={W - padX} y1={y(min)} y2={y(min)} />
        <path className="line" d={path} />
        {days.map((d, i) =>
          d.read ? <circle key={i} className={i === last ? "dot last" : "dot"} cx={x(i)} cy={y(d.rating)} r={i === last ? 5 : 3} /> : null,
        )}
        <text className="axis" x={padX} y={y(max) - 5}>
          {max}
        </text>
        <text className="axis" x={padX} y={y(min) + 13}>
          {min}
        </text>
        {marks.map((i) => (
          <text key={i} className={i === last ? "axis end" : "axis"} x={x(i)} y={H - 4} textAnchor={i === 0 ? "start" : i === last ? "end" : "middle"}>
            {label(i)}
          </text>
        ))}
      </svg>
    </div>
  );
}
