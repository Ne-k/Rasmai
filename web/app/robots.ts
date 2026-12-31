import type { MetadataRoute } from "next";
import { AI_CRAWLERS } from "@/lib/crawlers";
import { env } from "@/lib/env";

export const dynamic = "force-dynamic";

export default function robots(): MetadataRoute.Robots {
  const site = env.publicUrl();
  return {
    rules: [
      {
        userAgent: "*",
        allow: "/",
        // a shared profile is for whoever was given the link, the rest is someone's own data or
        // a sign-in step. None of it should turn up in a search result. The last is Anubis' maze for scrapers that ignore this file.
        disallow: ["/me", "/me/", "/p/", "/connect", "/connected", "/oauth", "/developers", "/link/?", "/api/", "/auth/", "/invite", "/.within.website/"],
      },
      { userAgent: AI_CRAWLERS, allow: "/llms.txt", disallow: "/" },
    ],
    sitemap: `${site}/sitemap.xml`,
    host: site,
  };
}
