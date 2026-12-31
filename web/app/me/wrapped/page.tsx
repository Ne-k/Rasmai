import type { Metadata } from "next";
import { getTranslations } from "next-intl/server";
import { Wrapped } from "@/components/wrapped/Wrapped";
// the rating plate is drawn by the dashboard's sheet
import "../dashboard.css";
import "./wrapped.css";

export async function generateMetadata(): Promise<Metadata> {
  const t = await getTranslations("wrapped");
  return {
    // somebody's own year: never a search result
    robots: { index: false, follow: false },
    title: t("metaTitle"),
    description: t("metaDescription"),
  };
}

export default function WrappedPage() {
  return <Wrapped />;
}
