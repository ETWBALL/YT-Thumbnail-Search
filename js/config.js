/**
 * Frontend runtime config.
 *
 * The page always calls the live search API.
 *   ?api=http://localhost:8000   override the API origin
 *
 * Persist an override with localStorage:
 *   thumbnailSearch.apiBase
 *
 * With no override, a page served on localhost from a port other than 8000
 * calls http://localhost:8000. Otherwise requests stay on the page origin,
 * which is correct when the UI is served by the API.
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

function forgetStoredMode() {
  try {
    if (typeof window !== "undefined") window.localStorage.removeItem("thumbnailSearch.mode");
  } catch {
    // Ignore storage access errors.
  }
}

function defaultApiBase() {
  if (typeof window === "undefined") return "";
  const { hostname, port, protocol } = window.location;
  const localHost = hostname === "localhost" || hostname === "127.0.0.1";
  if (!localHost || !port || port === "8000") return "";
  const apiHost = hostname === "127.0.0.1" ? "127.0.0.1" : "localhost";
  return `${protocol}//${apiHost}:8000`;
}

forgetStoredMode();

const apiParam = params.get("api");

export const config = {
  apiBase: apiParam || readStored("thumbnailSearch.apiBase") || defaultApiBase(),
  defaultLimit: 36,
};
