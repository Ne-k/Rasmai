import type { Metadata } from "next";
import { headers } from "next/headers";
import { cache } from "react";
import { DiscordEmbed } from "@/components/DiscordEmbed";
import { PublicProfile } from "@/components/PublicProfile";
import { buttons, embed, gallery, headline, type Embed } from "@/lib/embed";
import { env } from "@/lib/env";
import { clientKeyFromHeaders } from "@/lib/http";
import { internal } from "@/lib/internal";
import "../../me/dashboard.css";
import "../../me/look-scores.css";
import "../../me/look-panels.css";

const SLUG = /^[A-Za-z0-9_-]{10,64}$/;
const SITE = env.publicUrl();

type Shared = {
  name?: string; rating?: number; region?: string; charts?: number; updatedAt?: string;
  // what its owner chose for the card, set in the Account tab
  card?: { on?: boolean }; embed?: { region?: boolean; charts?: boolean }; colour?: string;
  visual?: string;
};

/**
 * The profile as anyone holding the link may read it, or nothing when the link is not in use.
 *
 * Cached for the render, because the page and the card above it both want it and the bot counts
 * every read against whoever asked. The visitor's address goes with the call for the same reason:
 * without it every reader of every profile shares one allowance, which is one shut door away from
 * no link preview at all.
 */
const shared = cache(async (slug: string): Promise<Shared | null> => {
  if (!SLUG.test(slug)) return null;
  try {
    const answer = await internal(`/internal/public/${slug}`, { client: clientKeyFromHeaders(await headers()) });
    if (!answer.ok) return null;
    const payload = (await answer.json()) as Shared;
    return String(payload.name || "").trim() ? payload : null;
  } catch {
    // the bot is unreachable: the page's own card still stands
    return null;
  }
});

// a shared link is for the people it was sent to, not for search engines. The picture is the one
// Discord shows above the link, so the two agree wherever a component embed cannot be used.
export async function generateMetadata({ params }: { params: Promise<{ slug: string }> }): Promise<Metadata> {
  const { slug } = await params;
  const profile = await shared(slug);
  const name = String(profile?.name || "").trim();
  const picture = profile?.card?.on !== false;
  return {
    title: name ? `${name} · a maimai profile` : "A maimai profile · Rasmai",
    description: name ? `${name}'s maimai DX rating and charts, shared with Rasmai.` : undefined,
    robots: { index: false, follow: false },
    // no picture when its owner switched it off, the same as the Discord card below
    openGraph: name
      ? { title: `${name} · a maimai profile`, ...(picture ? { images: [{ url: card(slug, profile!), width: 1200, height: 630 }] } : {}) }
      : undefined,
    twitter: name ? { card: picture ? "summary_large_image" : "summary" } : undefined,
  };
}

/**
 * Where the picture lives, with a stamp that moves when the profile does.
 *
 * Discord serves images through a proxy of its own that holds a copy far longer than it holds the
 * preview, and the copy is keyed on this address. Without something in it that changes, a rating
 * that has moved keeps showing last week's card and no amount of resharing helps.
 */
function card(slug: string, profile: Shared): string {
  const moved = Date.parse(String(profile.updatedAt || "")) || 0;
  const when = moved ? Math.floor(moved / 1000) : Number(profile.rating || 0);
  // the settings go in as well. A rating is read every few days, but a picture changes the moment
  // somebody picks a different one, and without this the proxy keeps handing out the old one.
  const chosen = JSON.stringify([profile.card, profile.embed, profile.colour, profile.visual]);
  let hash = 0;
  for (let i = 0; i < chosen.length; i += 1) hash = (Math.imul(hash, 31) + chosen.charCodeAt(i)) | 0;
  return `${SITE}/p/${slug}/card.png?v=${when}-${(hash >>> 0).toString(36)}`;
}

/**
 * The card a shared profile unfurls into when its link is pasted in Discord.
 *
 * Only what the page's own header shows to anyone holding the link: the picture, the name, the
 * rating, the region and how many charts are behind it. The sections a player opted into, their
 * best 50 and their recent plays, stay on the page. Opening a link is a choice; a card in a channel
 * is seen by everyone there.
 *
 * A profile that is switched off answers as if it never existed, so it gets no card either.
 */
function unfurl(slug: string, profile: Shared): Embed | null {
  const name = String(profile.name || "").trim();
  const rating = Number(profile.rating || 0);
  if (!name || !rating) return null;

  const here = `${SITE}/p/${slug}`;
  const wants = { region: true, charts: true, ...(profile.embed ?? {}) };
  const charts = Number(profile.charts || 0);
  const parts = [`**${rating.toLocaleString("en")}** rating`];
  if (wants.region) parts.push(String(profile.region || "").toUpperCase() === "JP" ? "Japan" : "international");
  if (wants.charts && charts) parts.push(`${charts.toLocaleString("en")} charts scored`);
  const tint = /^#[0-9a-f]{6}$/i.test(String(profile.colour ?? "")) ? String(profile.colour) : "#ff3d8f";
  return embed(tint, [
    // the picture is the owner's to leave off, and then the card is the headline and the buttons
    profile.card?.on === false
      ? null
      : gallery([{ url: card(slug, profile), description: `${name}, ${rating.toLocaleString("en")} rating` }]),
    headline(name, here, [parts.join(" · ")], { image: `${SITE}/app/icon-512.png` }),
    buttons({ label: "See the profile", url: here }),
  ]);
}

export default async function SharedProfilePage({ params }: { params: Promise<{ slug: string }> }) {
  const { slug } = await params;
  const profile = await shared(slug);
  const card = profile ? unfurl(slug, profile) : null;
  return (
    <>
      {card ? <DiscordEmbed embed={card} /> : null}
      <PublicProfile slug={slug} />
    </>
  );
}
