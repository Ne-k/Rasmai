import { ImageResponse } from "next/og";

export const alt = "Rasmai · maimai DX rating bot for Discord";
export const size = { width: 1200, height: 630 };
export const contentType = "image/png";

/** The card that shows when a Rasmai link is pasted anywhere. Drawn at build time from the brand. */
export default async function Image() {
  return new ImageResponse(
    (
      <div
        style={{
          width: "100%",
          height: "100%",
          display: "flex",
          flexDirection: "column",
          justifyContent: "center",
          padding: "0 92px",
          background: "#0e1530",
          color: "#f4f1ea",
          fontFamily: "sans-serif",
        }}
      >
        <div style={{ display: "flex", fontSize: 26, letterSpacing: 6, color: "#a3acd0", textTransform: "uppercase" }}>
          a discord bot for maimai dx
        </div>
        <div style={{ display: "flex", fontSize: 96, fontWeight: 800, lineHeight: 1.05, marginTop: 18 }}>
          See which charts
        </div>
        <div style={{ display: "flex", fontSize: 96, fontWeight: 800, lineHeight: 1.05, color: "#ff73ad" }}>
          to play next.
        </div>
        <div style={{ display: "flex", fontSize: 30, color: "#c4cbe6", marginTop: 30, maxWidth: 900 }}>
          Rasmai looks at your scores and tells you which charts to play to raise your rating.
        </div>
        <div style={{ display: "flex", marginTop: 46, fontSize: 26, color: "#62d6f0", letterSpacing: 2 }}>
          rasmai.lol
        </div>
      </div>
    ),
    size,
  );
}
