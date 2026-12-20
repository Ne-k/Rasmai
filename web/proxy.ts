import { NextResponse, type NextRequest } from "next/server";
import { AI_CRAWLER_AGENT } from "@/lib/crawlers";
import { buttons, embed, headline, say, serialise } from "@/lib/embed";

// the link-preview fetchers of chat apps and social sites; search engines are left out, so they index the PDF itself
const PREVIEWERS = /Discordbot|Twitterbot|facebookexternalhit|Facebot|Slackbot|TelegramBot|WhatsApp|LinkedInBot|redditbot|Bluesky|Mastodon|Embedly|Iframely|SkypeUriPreview|vkShare/i;

const TITLE = "Predicting Rating Gains in maimai DX";
const DESCRIPTION = "How Rasmai works out which charts will raise your rating, based on how you play. 19 pages.";

/** A PDF cannot carry an embed, so a previewer asking for the whitepaper gets the tags for one instead. People still get the PDF. */
export function proxy(request: NextRequest) {
  const agent = request.headers.get("user-agent") ?? "";
  // robots.txt and llms.txt are left out of the matcher, so a refused crawler can still read why and what Rasmai is
  if (AI_CRAWLER_AGENT.test(agent)) return new NextResponse("Forbidden", { status: 403, headers: { "Content-Type": "text/plain" } });
  if (request.nextUrl.pathname !== "/whitepaper.pdf" || !PREVIEWERS.test(agent)) return NextResponse.next();
  const site = (process.env.MAIMAI_PUBLIC_URL ?? "https://rasmai.lol").trim().replace(/\/+$/, "");
  const pdf = `${site}/whitepaper.pdf`;
  const card = serialise(embed("#ff5c9f", [
    headline(TITLE, pdf, ["How Rasmai works out which charts will raise your rating, based on how you play."], { image: `${site}/app/icon-512.png` }),
    say("-# 19 pages"),
    buttons({ label: "Read the whitepaper", url: pdf }, { label: "Add to Discord", url: `${site}/invite` }),
  ]));
  const html = `<!doctype html><html lang="en"><head><meta charset="utf-8"><title>${TITLE}</title>
<meta name="description" content="${DESCRIPTION}">
<meta name="theme-color" content="#ff5c9f">
<meta property="og:type" content="article">
<meta property="og:site_name" content="Rasmai">
<meta property="og:title" content="${TITLE}">
<meta property="og:description" content="${DESCRIPTION}">
<meta property="og:url" content="${site}/whitepaper.pdf">
<meta name="twitter:card" content="summary">
${card ? `<script id="discord:component-embed" type="application/json">${card}</script>` : ""}
</head><body><a href="/whitepaper.pdf">${TITLE}</a></body></html>`;
  // no-store, so no cache between here and the reader can hand this page to a person asking for the PDF
  return new NextResponse(html, {
    headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store", Vary: "User-Agent" },
  });
}

export const config = { matcher: "/((?!robots\\.txt$|llms\\.txt$).*)" };
