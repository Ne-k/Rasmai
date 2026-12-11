"use client";

import { Suspense } from "react";
import { useSearchParams } from "next/navigation";
import { Shell } from "@/components/Shell";
import { useTranslations } from "next-intl";

export default function ConnectedPage() {
  const t = useTranslations("flow");
  return (
    <Suspense fallback={<div className="frame"><p className="hint" style={{ padding: "60px 0" }}>{t("loading")}</p></div>}>
      <Connected />
    </Suspense>
  );
}

function Connected() {
  const params = useSearchParams();
  const t = useTranslations("flow");
  const footer = useTranslations("footer");
  const commandNames = { analyze: "/analyze", plan: "/plan", new: "/new", profile: "/profile" } as const;
  // the address is anyone's to write, so only what a sign-in can hand over is shown: a name the game's length, a region's short name, a number
  const given = (name: string, shape: RegExp, otherwise: string) => (shape.test(params.get(name) ?? "") ? params.get(name)! : otherwise);
  const player = given("player", /^.{1,8}$/u, "");
  const region = given("region", /^[a-z]{2,10}$/, "-").toUpperCase();
  const rating = given("rating", /^\d{1,5}$/, "-");

  return (
    <Shell tag="done" lit={3} done footLeft={footer("notAffiliated")}>
      <h1>{t.rich("linkedTitle", { em: (c) => <em>{c}</em> })}</h1>
      <p className="lede">{player ? t.rich("signedInAs", { name: player, b: (c) => <b>{c}</b> }) : t("linkedGeneric")}</p>

      <div className="card-row">
        <div className="stat">
          <div className="k">{t("rating")}</div>
          <div className="v">{rating}</div>
        </div>
        <div className="stat">
          <div className="k">{t("labelRegion")}</div>
          <div className="v">{region}</div>
        </div>
      </div>

      <div className="btn-row">
        <a className="button pink" href="/me/">
          {t("openDashboard")}
        </a>
      </div>

      <h2 className="subhead">{t("usingBot")}</h2>
      <ul className="cmds">
        {Object.entries(commandNames).map(([key, cmd]) => (
          <li key={cmd}>
            <code>{cmd}</code>
            <span>{t(`nextCommands.${key as keyof typeof commandNames}`)}</span>
          </li>
        ))}
      </ul>
      <p className="hint" style={{ marginTop: 18 }}>
        {t("closeTab")}
      </p>
    </Shell>
  );
}
