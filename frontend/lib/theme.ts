export const THEME_KEY = "resurge-theme";

/** Runs in <head> before the page paints, so a saved light/dark choice never flashes the other theme. Kept tiny: the
 * server allows inline scripts by hash only, and computes the hashes from the built page. */
export const THEME_SCRIPT =
  `try{var t=localStorage.getItem("${THEME_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t}catch(e){}`;
