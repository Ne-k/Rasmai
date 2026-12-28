// not in components/Theme.tsx: from a client file the layout gets a reference to a chunk, not the string, and React fails to hydrate while <head> waits for it (facebook/react#37630)
export const THEME_KEY = "rasmai-theme";
export const THEME_COLORS = { light: "#f4f6fc", dark: "#0e1530" };

/** Runs before paint: applies the saved theme so the page never flashes the other one, and writes the browser-chrome
 *  colour and colour-scheme hint to match. Light unless the reader chose dark; the device setting is not consulted. */
export const THEME_BOOT = `(function(){var d=false;try{d=localStorage.getItem(${JSON.stringify(THEME_KEY)})==="dark";}catch(e){}if(d)document.documentElement.setAttribute("data-theme","dark");function s(n,v){var m=document.querySelector('meta[name="'+n+'"]');if(!m){m=document.createElement("meta");m.setAttribute("name",n);document.head.appendChild(m);}m.setAttribute("content",v);}s("theme-color",d?${JSON.stringify(THEME_COLORS.dark)}:${JSON.stringify(THEME_COLORS.light)});s("color-scheme",d?"dark":"light");})();`;
