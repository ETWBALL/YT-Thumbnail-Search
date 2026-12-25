/**
 * Frontend runtime config.
 *
 * Switch modes without a rebuild:
 *   ?mode=mock   fixture results (default while the backend is unfinished)
 *   ?mode=live   call the real search API
 *   ?api=http://localhost:8000   override the API origin in live mode
 *
 * Persist a choice with localStorage keys:
 *   thumbnailSearch.mode
 *   thumbnailSearch.apiBase
 */

const params = new URLSearchParams(
  typeof window !== "undefined" ? window.location.search : "",
);

function readStored(key) {
  try {
    return typeof window !== "undefined" ? window.localStorage.getItem(key) : null;
  } catch {
    return null;
  }
}

const modeParam = params.get("mode");
const apiParam = params.get("api");

export const config = {
  mode: modeParam || readStored("thumbnailSearch.mode") || "mock",
  apiBase: apiParam || readStored("thumbnailSearch.apiBase") || "",
  defaultLimit: 36,
  mockDelayMs: 160,
  mockRerankDelayMs: 420,
};

export function isMockMode() {
  return config.mode !== "live";
}
