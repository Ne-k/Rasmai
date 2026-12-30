import { ImageResponse } from "next/og";

export const alt = "Rasmai · maimai DX score tracker and Discord bot";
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
          All your maimai scores
        </div>
        <div style={{ display: "flex", fontSize: 96, fontWeight: 800, lineHeight: 1.05, color: "#ff73ad" }}>
          in one place.
        </div>
        <div style={{ display: "flex", fontSize: 30, color: "#c4cbe6", marginTop: 30, maxWidth: 900 }}>
          Best 50, rating history and what to play next. Works with maimai DX NET, Kamaitachi, Mythos and Missless.
        </div>
        <div style={{ display: "flex", marginTop: 46, fontSize: 26, color: "#62d6f0", letterSpacing: 2 }}>
          rasmai.lol
        </div>
      </div>
    ),
    size,
  );
}
