export type Theme = "light" | "dark";

export const THEME_STORAGE_KEY = "fa-theme";

/**
 * Inline script for <head>: applies a saved light/dark choice before first
 * paint, so the page never flashes the other theme. With nothing saved, the
 * CSS follows the system setting.
 */
export const THEME_INIT_SCRIPT = `(function(){try{var t=localStorage.getItem("${THEME_STORAGE_KEY}");if(t==="light"||t==="dark")document.documentElement.dataset.theme=t;}catch(e){}})();`;
