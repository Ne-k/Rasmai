import type { Metadata } from "next";
import { cookies } from "next/headers";
import { DEVELOPERS_URL } from "@/components/Contact";
import { DiscordEmbed } from "@/components/DiscordEmbed";
import { MastheadNav } from "@/components/Shell";
import { ThemeToggle } from "@/components/Theme";
import { ServersNotice } from "@/components/Servers";
import { Ring } from "@/components/Ring";
import { buttons, embed, headline, rule, say } from "@/lib/embed";
import { env } from "@/lib/env";
import { hasSession } from "@/lib/session";
import { getTranslations } from "next-intl/server";
import "./landing.css";

const SAMPLE = [
  { tier: "master", label: "MASTER 13+", title: "Dragoon", from: "99.12", to: "100.50", ranks: "SS → SSS+", odds: "14%", gain: "+22" },
  { tier: "master", label: "MASTER 13", title: "Starlight Disco", from: "98.60", to: "100.50", ranks: "S+ → SSS+", odds: "11%", gain: "+19" },
  { tier: "master", label: "MASTER 13+", title: "Oshama Scramble!", from: "99.71", to: "100.50", ranks: "SS+ → SSS+", odds: "19%", gain: "+11" },
  { tier: "master", label: "MASTER 13+", title: "Imitation:Loud Lounge", from: "97.94", to: "99.00", ranks: "S → SS", odds: "26%", gain: "+9" },
];

// the same made-up player's best 50 on each server, to show that the scores stay apart
const SERVER_SAMPLE = [
  { id: "official", server: "", rating: "14,380", rows: [
    { tier: "master", label: "MASTER 13+", title: "Oshama Scramble!", score: "100.50", rating: 306 },
    { tier: "master", label: "MASTER 13", title: "conflict", score: "100.50", rating: 303 },
    { tier: "master", label: "MASTER 13+", title: "Dragoon", score: "100.12", rating: 296 },
  ] },
  { id: "mythos", server: "Mythos", rating: "14,710", rows: [
    { tier: "master", label: "MASTER 13+", title: "Imitation:Loud Lounge", score: "100.50", rating: 312 },
    { tier: "master", label: "MASTER 14", title: "conflict", score: "100.07", rating: 306 },
    { tier: "master", label: "MASTER 14", title: "Garakuta Doll Play", score: "99.61", rating: 298 },
  ] },
  { id: "missless", server: "Missless", rating: "13,920", rows: [
    { tier: "master", label: "MASTER 13", title: "Starlight Disco", score: "100.50", rating: 301 },
    { tier: "expert", label: "EXPERT 13", title: "Glorious Crown", score: "100.50", rating: 297 },
    { tier: "expert", label: "EXPERT 13+", title: "PANDORA PARADOXXX", score: "99.20", rating: 286 },
  ] },
];

// where scores can come from, and the command that links each; names, so only the words about them are translated
const SOURCES = [
  { key: "official", name: "maimai DX NET", command: "/login" },
  { key: "kamaitachi", name: "Kamaitachi", command: "/login region:Kamaitachi" },
  { key: "mythos", name: "Mythos", command: "/login region:Mythos" },
  { key: "missless", name: "Missless", command: "/login region:Missless" },
] as const;

export async function generateMetadata(): Promise<Metadata> {
  const home = await getTranslations("home");
  const tagline = (await getTranslations("meta"))("tagline");
  return {
    // the layout's "%s · Rasmai" template reaches only the pages below it, so the home page names itself
    title: { absolute: `${home("metaTitle")} · Rasmai` },
    description: tagline,
    alternates: { canonical: "/" },
    openGraph: { title: `${home("metaTitle")} · Rasmai`, description: tagline, url: "/", siteName: "Rasmai", images: ["/opengraph-image"] },
  };
}

// the marks and command names are not words; the titles and descriptions come from the translations by key
const FEATURES = [
  { key: "analyze", mark: "rank_sssp", command: "/analyze" },
  { key: "plan", mark: "best50", command: "/plan" },
  { key: "session", mark: "plays", command: "/session" },
  { key: "new", mark: "new", command: "/new" },
  { key: "profile", mark: "pb", command: "/profile" },
  { key: "plates", mark: "plate", command: "/plates /area" },
] as const;

// the accounts every server can pick (SOURCES in rasmai/scraping/news.py); names, so not translated
const NEWS_SOURCES = ["Preformai International", "Maimai Official", "Laundromai", "KING of Performai", "ALL.Net"];

// an example of a card as the bot posts it: the English first, the Japanese original quoted under it.
// It is what Discord shows in either language, so it is not translated.
const NEWS_SAMPLE = {
  name: "ALL.Net",
  handle: "@allnet_info · X",
  text: "Scheduled maintenance: ALL.Net services will be unavailable from 2:00 to 6:00 JST. Online play and maimai DX NET can't be used during that time.",
  original: "【メンテナンスのお知らせ】2:00〜6:00の間、ALL.Netサービスを停止いたします。",
};

// what the site is, in the shape search engines read. Only facts that are on the page anyway.
// WebSite is what Google reads for the site name it shows above a result
const STRUCTURED = {
  "@context": "https://schema.org",
  "@graph": [
    { "@type": "WebSite", name: "Rasmai", url: "https://rasmai.lol/" },
    {
      "@type": "SoftwareApplication",
      name: "Rasmai",
      applicationCategory: "GameApplication",
      applicationSubCategory: "Discord bot",
      operatingSystem: "Any",
      url: "https://rasmai.lol/",
      description:
        "A maimai DX score tracker for Discord and the web: best 50, rating history, strong and weak patterns, and charts to play next. It reads maimai DX NET, Kamaitachi, Mythos and Missless.",
      isAccessibleForFree: true,
      offers: { "@type": "Offer", price: "0", priceCurrency: "USD" },
      author: { "@type": "Person", name: "nek_ng" },
    },
  ],
};

const SITE = env.publicUrl();

// what a link to the front page turns into in Discord, which is where nearly every link to this site
// gets pasted
const UNFURL = embed("#ff3d8f", [
  headline("Rasmai", `${SITE}/`, ["A maimai DX bot for Discord."], { image: `${SITE}/app/icon-512.png` }),
  say(
    "All your maimai DX scores in one place, in Discord or on the web.\n\n"
    + "- **Best 50 and rating history**\n"
    + "- **What to play**, with the odds for each target\n"
    + "- **A plan** for your next thousand rating\n"
    + "- **Your strong and weak patterns**\n"
    + "- **Kamaitachi, Mythos and Missless** as well as maimai DX NET\n"
    + "- **maimai news** posted in your server as it's out\n"
    + "- **A web dashboard** with all your scores",
  ),
  rule(),
  buttons(
    { label: "Add to Discord", url: `${SITE}/invite` },
    { label: "Open the dashboard", url: `${SITE}/me/` },
    { label: "Link your account", url: `${SITE}/link/` },
  ),
]);

export default async function LandingPage() {
  const t = await getTranslations("home");
  const footer = await getTranslations("footer");
  // the dashboard is for people who are signed in; everyone else is offered the way in instead
  const signedIn = hasSession(await cookies());
  const tags = { b: (c: React.ReactNode) => <b>{c}</b>, em: (c: React.ReactNode) => <em>{c}</em>, code: (c: React.ReactNode) => <code>{c}</code> };
  const paper = { link: (c: React.ReactNode) => <a href="/whitepaper.pdf">{c}</a> };
  const helper = { ...tags, link: (c: React.ReactNode) => <a href="/extension/">{c}</a> };
  return (
    <>
      <DiscordEmbed embed={UNFURL} />
      <script type="application/ld+json" dangerouslySetInnerHTML={{ __html: JSON.stringify(STRUCTURED) }} />
    <div className="frame landing">
      <header className="masthead">
        <Ring lit={0} size={34} />
        <div className="wordmark">
          Ras<span>mai</span>
        </div>
        <MastheadNav current="home" />
        <ThemeToggle />
      </header>
      <ServersNotice />

      {/* the landmark screen readers jump to past the header, as every other page has through its shell */}
      <main>
      <section className="hero">
        <div className="hero-copy">
          <p className="eyebrow">{t("eyebrow")}</p>
          <h1>{t.rich("title", tags)}</h1>
          <p className="lede">{t("lede")}</p>
          <div className="btn-row">
            <a className="button pink" href="/invite">
              {t("addToDiscord")}
            </a>
            <a className="button ghost" href="/me/">
              {signedIn ? t("openDashboard") : t("signInButton")}
            </a>
          </div>
          <p className="reads">
            {t("reads")} <a href="#servers">{SOURCES.map((source) => <b key={source.key}>{source.name}</b>)}</a>
          </p>
        </div>
        <div className="hero-shot" role="group" aria-label={t("demoLabel")}>
          <div className="image">
            <div className="image-head">
              <span className="image-eyebrow">{t("demoEyebrow")}</span>
              <span className="image-name">{t("demoName")}</span>
              <span className="image-figure">
                <span className="count" role="img" aria-label="+61" />
                <small>{t("demoTotal")}</small>
              </span>
            </div>
            <table>
              <thead>
                <tr>
                  <th>#</th>
                  <th>{t("columns.chart")}</th>
                  <th>{t("columns.achievement")}</th>
                  <th>{t("columns.rank")}</th>
                  <th>{t("columns.odds")}</th>
                  <th>{t("columns.gain")}</th>
                </tr>
              </thead>
              <tbody>
                {SAMPLE.map((row, i) => (
                  <tr key={row.title} style={{ "--i": i } as React.CSSProperties}>
                    <td className="n">{i + 1}</td>
                    <td>
                      <span className="t">{row.title}</span>
                      <span className={`tier ${row.tier}`}>{row.label}</span>
                    </td>
                    <td className="num">
                      {row.from} → <b>{row.to}</b>
                    </td>
                    <td className="num">{row.ranks}</td>
                    <td className="num">{row.odds}</td>
                    <td className="num gain">{row.gain}</td>
                  </tr>
                ))}
              </tbody>
            </table>
            <div className="image-foot">
              <span>rasmai · maimai DX</span>
              <span>{t("demoFoot")}</span>
            </div>
          </div>
          <p className="hint method">{t.rich("method", paper)}</p>
        </div>
      </section>

      <section className="servers" id="servers" aria-labelledby="servers-title">
        <div className="servers-list">
          <h2 className="section-title" id="servers-title">{t("serversTitle")}</h2>
          <p>{t.rich("servers", tags)}</p>
          <dl>
            {SOURCES.map((source) => (
              <div key={source.key}>
                <dt>
                  {source.name}
                  <small>{t(`sources.${source.key}.kind`)}</small>
                </dt>
                <dd>
                  <p>{t.rich(`sources.${source.key}.body`, helper)}</p>
                  <code>{source.command}</code>
                </dd>
              </div>
            ))}
          </dl>
          <a className="button ghost" href="/link/">{t("linkingButton")}</a>
        </div>
        <div className="servers-shot">
          <fieldset className="image">
            <legend>{t("switchLabel")}</legend>
            <div className="switch">
              {SERVER_SAMPLE.map((each, i) => (
                <label key={each.id}>
                  <input type="radio" name="server" value={each.id} defaultChecked={i === 0} />
                  {each.server || t("official")}
                </label>
              ))}
            </div>
            {SERVER_SAMPLE.map((each) => (
              <div key={each.id} className={`on-server ${each.id}`}>
                <div className="image-head">
                  <span className="command">/b50{each.server && ` server:${each.server}`}</span>
                  <span className="image-figure">
                    {each.rating}
                    <small>{t("rating")}</small>
                  </span>
                </div>
                <ol>
                  {each.rows.map((row) => (
                    <li key={row.title}>
                      <span>
                        <span className="t">{row.title}</span>
                        <span className={`tier ${row.tier}`}>{row.label}</span>
                      </span>
                      <span>{row.score}%</span>
                      <b>{row.rating}</b>
                    </li>
                  ))}
                </ol>
              </div>
            ))}
            <div className="image-foot">
              <span>rasmai · maimai DX</span>
              <span>{t("switchFoot")}</span>
            </div>
          </fieldset>
          <p className="hint">{t.rich("apart", tags)}</p>
        </div>
      </section>

      <section className="commands" aria-labelledby="commands-title">
        <h2 className="section-title" id="commands-title">{t("commandsTitle")}</h2>
        <div className="features">
          {FEATURES.map((f) => (
            <article key={f.key} className="feature">
              <img src={`/marks/${f.mark}.svg`} alt="" width={44} height={44} />
              <div>
                <h3>{t(`features.${f.key}.title`)}</h3>
                <p>{t(`features.${f.key}.body`)}</p>
              </div>
              <code>{f.command}</code>
            </article>
          ))}
        </div>
        <p className="all-commands">
          <a href="/commands/">{t("allCommands")}</a>
        </p>
      </section>

      <section className="news" aria-labelledby="news-title">
        <div className="news-copy">
          <h2 className="section-title" id="news-title">{t("newsTitle")}</h2>
          <p>{t.rich("news", tags)}</p>
          <ul className="news-sources" aria-label={t("newsSourcesLabel")}>
            {NEWS_SOURCES.map((name) => <li key={name}>{name}</li>)}
          </ul>
          <a className="button" href="/invite">{t("newsButton")}</a>
        </div>
        <figure className="news-card" aria-label={t("newsCardLabel")}>
          <div className="news-head">
            <img src="/marks/news.svg" alt="" width={28} height={28} />
            <b>{NEWS_SAMPLE.name}</b>
            <span>{NEWS_SAMPLE.handle}</span>
          </div>
          <p>{NEWS_SAMPLE.text}</p>
          <blockquote lang="ja">{NEWS_SAMPLE.original}</blockquote>
          <figcaption className="news-foot">
            <span>{t("newsFoot")}</span>
            <span>rasmai.lol</span>
          </figcaption>
        </figure>
      </section>

      <section className="closing">
        <div>
          <h2 className="section-title">{t("dashboardTitle")}</h2>
          <p>{t("dashboard")}</p>
          <a className="button ghost" href="/me/">
            {signedIn ? t("dashboardButton") : t("signInMore")}
          </a>
        </div>
        <div className="hero-ring" aria-hidden="true">
          <Ring size={260} chase />
        </div>
      </section>
      </main>

      <footer className="foot">
        <span>
          {footer.rich("createdBy", tags)} · {footer("notAffiliated")} · <a href="/privacy/">{footer("privacy")}</a> ·{" "}
          <a href="/terms/">{footer("terms")}</a> · <a href={DEVELOPERS_URL}>{footer("developers")}</a>
        </span>
        {/* <span>
          <a href="https://github.com/Ne-k/razmai">source on GitHub</a>
        </span> */}
      </footer>
    </div>
    </>
  );
}
