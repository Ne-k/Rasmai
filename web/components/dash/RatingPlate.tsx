import { useState, type CSSProperties } from "react";
import { STAR, ratingBand, ratingDigits, ratingStep } from "./band";
import { useNewLook } from "./bits";

/** The rating on its plate, as the images draw it: the band's colour, a cell per digit, a star per 250-point step.
 *  Under the new look the game's own plate for the band goes under the digits once it has loaded (new-look.css); kiwami has none. */
export function RatingPlate({ rating }: { rating: number }) {
  const band = ratingBand(rating);
  const { digits, pad } = ratingDigits(rating);
  const stars = ratingStep(rating);
  const [base, setBase] = useState<"" | "on" | "off">("");
  const look = useNewLook();
  return (
    <span className={`rplate${base === "on" ? " game" : ""}`} style={{ "--band": band.fill } as CSSProperties} role="img"
          aria-label={`rating ${rating}, ${band.key}${stars ? `, step ${stars}` : ""}`}>
      {base === "off" || !look || band.key === "kiwami" ? null : (
        <img hidden loading="lazy" className="rp-base" src={`/api/game-icon/plate-${band.key}`} alt="" onLoad={() => setBase("on")} onError={() => setBase("off")} />
      )}
      <span className="rp-side" aria-hidden>
        <span className="rp-label">rating</span>
        {stars ? (
          <span className="rp-stars">
            {Array.from({ length: stars }, (_, i) => (
              <svg key={i} viewBox="0 0 128 128"><polygon points={STAR} /></svg>
            ))}
          </span>
        ) : null}
      </span>
      <span className="rp-cells" aria-hidden>
        {digits.map((d, i) => <i key={i} className={i < pad ? "off" : undefined}>{d}</i>)}
      </span>
    </span>
  );
}
