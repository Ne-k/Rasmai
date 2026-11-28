import type { Metadata } from "next";
import { Dash } from "@/components/dash/Dash";
import { LOOK_BOOT } from "@/components/dash/look";
import { getTranslations } from "next-intl/server";
import "./dashboard.css";
// scoped to html[data-look="new"], which look.ts sets from the images switch
import "./new-look.css";
import "./new-look-scores.css";
import "./new-look-panels.css";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("dash");
  return {
    // somebody's own scores: never a search result
    robots: { index: false, follow: false },
    title: t("metaTitle"),
    description: t("metaDescription"),
  };
}

export default function MePage() {
  return (
    <>
      <script dangerouslySetInnerHTML={{ __html: LOOK_BOOT }} />
      <Dash />
    </>
  );
}
