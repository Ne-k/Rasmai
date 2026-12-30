# Linking accounts

`/login` starts them all. The dashboard's Account tab can link maimai DX NET and Kamaitachi too.

| Account | How it links |
|---|---|
| maimai DX NET, International | Sign in at the Aime gateway, then press link in the browser extension or paste one cookie. Rasmai never sees your password. |
| maimai DX NET, Japan | Your SEGA ID, password and Aime card number, stored encrypted. |
| Mythos | The access code uni.mythos.fun shows for your card. Rasmai swaps it for a sign-in and doesn't keep the code. |
| Missless | The browser extension, or your missless.net sign-in pasted into the box in Discord. |
| Kamaitachi | Approve Rasmai on Kamaitachi. You don't need a maimai sign-in. |

Mythos and Missless scores stay out of your official rating and best 50. They do count toward the predictions.

## The browser extension

The Aime sign-in helper hands your maimai or Missless sign-in to Rasmai, or to another app you approve. Get it for [Chrome and Edge](https://chromewebstore.google.com/detail/aime-sign-in-helper/neekcgoeopejbnccgepdbakgojojicpm) or [Firefox](https://addons.mozilla.org/firefox/addon/aime-sign-in-helper/). It also runs in Firefox on Android and in Gear Browser on iPhone and iPad. Missless needs version 1.2.0 or newer.

You approve or decline in the extension's own popup, which names the app and the site it sends you to. A card taps the reader when you approve. The popup follows your browser's light or dark mode.

![The extension asking to share a Missless sign-in, the same popup in dark mode after approval, and its popup on a Rasmai link page](screenshots/extension.png)

The source is in `extension/`. `bash tools/pack_extension.sh` writes the Chrome and Firefox store zips to `dist/`.

## Using the sign-in from your own app

Your own app can ask a player for their sign-in through Rasmai's OAuth 2.0: `maimai:clal` for maimai DX NET (International) or `missless:session` for Missless. The player approves it in the extension. Apps with no website, such as a Discord bot, can use it too. The guide is at `/developers/docs/` on the site, and its source is in `web/app/developers/docs/`.
