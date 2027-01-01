import type { Metadata } from "next";
import { Code, places } from "../parts";

export const metadata: Metadata = { title: "Linking without OAuth" };

export default async function Extension() {
  const { site, base } = await places();
  return (
    <>
      <h1>Linking without OAuth</h1>
      <p className="dp-lede">
        The Aime sign-in helper can also hand a maimai sign-in straight to your own site, with no Rasmai application. Three ways, least
        work first. The player always sees which host gets the sign-in before they press.
      </p>
      <p>
        The popup only looks at a page served over <code>https</code>, or over <code>http</code> on <code>localhost</code> while
        developing. Anywhere else it offers to copy.
      </p>
      <p>
        These suit a bot with its own link page. For anything else, <a href={`${base}/docs/`}>OAuth</a> is the better fit: the
        player never has to open the extension&apos;s popup. A Missless sign-in only comes through OAuth.
      </p>

      <h2 id="nothing">0. Do nothing</h2>
      <p>
        On a page that declares nothing, the popup&apos;s button copies the cookie to the clipboard. If your site has a paste box,
        it already works.
      </p>

      <h2 id="input">1. Mark your input</h2>
      <p>The button types the cookie into it the way a person would, and the player presses your submit button.</p>
      <Code>{`<input name="clal">
<!-- or any name, with the attribute -->
<input name="token" data-aime-cookie>`}</Code>

      <h2 id="form">2. Declare a form</h2>
      <p>One press links. The extension posts the form to your own origin with the cookie added, then follows your redirect.</p>
      <Code>{`<form data-aime-link="token" action="/api/login" method="post" hidden>
  <input type="hidden" name="code" value="…">
</form>`}</Code>
      <p>
        The cookie is sent under the name in <code>data-aime-link</code>, as <code>application/x-www-form-urlencoded</code>. A
        form whose <code>action</code> is on another origin is refused.
      </p>

      <h2 id="verified">Verified bots</h2>
      <p>
        The popup tells the player whether the site about to get their sign-in is a bot it knows. A verified bot is named with a
        tick. Any other site still works, but it is marked &quot;not a verified bot&quot; and the player has to press twice.
      </p>
      <p>
        A site proves it is verified with a grant: a short note signed by Rasmai that names the site&apos;s origin and runs out
        within a day. To be listed, ask Rasmai&apos;s developer.
      </p>
      <Code>{`GET ${site}/api/grant?origin=https://your.site
    200 { "ok": true, "grant": "<body>.<signature>.<signature>", "name": "Your bot", "exp": 1790000000 }
    404 your origin is not listed`}</Code>
      <p>
        Fetch it from your server now and then (an hour&apos;s cache is plenty), then put it on your page as{" "}
        <code>data-aime-grant=&quot;&lt;grant&gt;&quot;</code>, on the input, the form, or any element.
      </p>
    </>
  );
}
