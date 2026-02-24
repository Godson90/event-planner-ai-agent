(function () {
  const THEME_KEY = "event_planner_theme";
  const DARK = "dark";
  const LIGHT = "light";

  function pageRoot() {
    return document.querySelector(".am-page") || document.querySelector(".auth-page");
  }

  function currentThemeFromRoot(root) {
    if (!root) return LIGHT;
    if (root.classList.contains("am-page-dark") || root.classList.contains("auth-page-dark")) {
      return DARK;
    }
    return LIGHT;
  }

  function applyTheme(theme) {
    const root = pageRoot();
    if (!root) return;

    root.classList.toggle("am-page-dark", theme === DARK);
    root.classList.toggle("auth-page-dark", theme === DARK);
    document.documentElement.setAttribute("data-theme", theme);

    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.setAttribute("aria-pressed", String(theme === DARK));
      button.textContent = theme === DARK ? "Switch to Light" : "Switch to Dark";
    });
  }

  function pickInitialTheme(root) {
    const saved = localStorage.getItem(THEME_KEY);
    if (saved === DARK || saved === LIGHT) {
      return saved;
    }
    // Respect the page default if one exists.
    const pageDefault = currentThemeFromRoot(root);
    if (pageDefault === DARK) return DARK;

    if (window.matchMedia && window.matchMedia("(prefers-color-scheme: dark)").matches) {
      return DARK;
    }
    return LIGHT;
  }

  function initThemeToggle() {
    const root = pageRoot();
    if (!root) return;

    const initialTheme = pickInitialTheme(root);
    applyTheme(initialTheme);

    document.querySelectorAll("[data-theme-toggle]").forEach((button) => {
      button.addEventListener("click", () => {
        const next = currentThemeFromRoot(pageRoot()) === DARK ? LIGHT : DARK;
        localStorage.setItem(THEME_KEY, next);
        applyTheme(next);
      });
    });
  }

  if (document.readyState === "loading") {
    document.addEventListener("DOMContentLoaded", initThemeToggle);
  } else {
    initThemeToggle();
  }
})();
