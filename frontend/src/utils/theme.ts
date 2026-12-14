export type ThemeMode = "dark" | "light";

const THEME_STORAGE_KEY = "expense-tracker-theme";

export function getInitialTheme(): ThemeMode {
  try {
    return window.localStorage.getItem(THEME_STORAGE_KEY) === "light" ? "light" : "dark";
  } catch {
    return "dark";
  }
}

export function themeIcon(mode: ThemeMode): string {
  return mode === "light" ? "/icon-light.svg" : "/favicon.svg";
}

export function applyTheme(mode: ThemeMode): void {
  document.documentElement.dataset.theme = mode;
  const icon = document.querySelector<HTMLLinkElement>('link[rel="icon"][type="image/svg+xml"]');
  if (icon) icon.href = themeIcon(mode);
  try {
    window.localStorage.setItem(THEME_STORAGE_KEY, mode);
  } catch {
    // Ignore storage unavailability
  }
}
