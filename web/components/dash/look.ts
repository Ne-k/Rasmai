const LOOK_KEY = "rasmai-look";

const NIGHT = "#0e1530";

/** Runs before paint on /me with the saved choice, so the dashboard does not flash the usual look. */
export const LOOK_BOOT = `(function(){try{if(localStorage.getItem(${JSON.stringify(LOOK_KEY)})==="new"){document.documentElement.dataset.look="new";var m=document.querySelector('meta[name="theme-color"]');if(m)m.setAttribute("content",${JSON.stringify(NIGHT)});}}catch(e){}})();`;

/** Sets or clears html[data-look] for the new-look CSS and saves the choice for LOOK_BOOT. */
export function wearLook(on: boolean) {
  if (on) {
    document.documentElement.dataset.look = "new";
    document.querySelector('meta[name="theme-color"]')?.setAttribute("content", NIGHT);
  } else delete document.documentElement.dataset.look;
  try {
    localStorage.setItem(LOOK_KEY, on ? "new" : "");
  } catch {
    // private windows refuse storage; the look still follows the switch once /api/me answers
  }
}
