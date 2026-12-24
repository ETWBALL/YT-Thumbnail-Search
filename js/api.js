/**
 * Search API client.
 *
 * This is the only module the UI uses to talk to search. Mock fixtures live
 * behind the same functions so the page can be reviewed before the backend
 * lands. Flip `config.mode` to `"live"` (or open `?mode=live`) to hit HTTP.
 *
 * Expected contract
 * -----------------
 * GET {apiBase}/api/search?q=<query>&limit=<n>
 * GET {apiBase}/api/similar?video_id=<id>&limit=<n>
 *
 * Optional query params the UI may send later (ignored until the backend
 * supports them): sort=match|outlier
 *
 * Response shape (both endpoints):
 * {
 *   "results": [
 *     {
 *       "video_id": "dQw4w9WgXcQ",
 *       "title": "Video title",
 *       "channel": "Channel name",
 *       "views": 1234567,              // optional
 *       "ocr_text": "TEXT ON THUMB",   // optional
 *       "score": 0.91,                 // optional relevance
 *       "outlier_score": 3.2,          // optional, shown as "3.2x"
 *       "match": "visual" | "text" | "both"  // optional
 *     }
 *   ]
 * }
 *
 * Extra fields are ignored. Missing optional fields simply hide the
 * corresponding UI (views, OCR, outlier badge, match pill).
 */

import { config, isMockMode } from "./config.js";
import { mockSearch, mockSimilar } from "./mock.js";

export class SearchApiError extends Error {
  constructor(message, { status, cause } = {}) {
    super(message);
    this.name = "SearchApiError";
    this.status = status;
    this.cause = cause;
  }
}

function apiUrl(path, params) {
  const base = config.apiBase.replace(/\/$/, "");
  const url = new URL(path, base || window.location.origin);
  for (const [key, value] of Object.entries(params)) {
    if (value !== undefined && value !== null && value !== "") {
      url.searchParams.set(key, String(value));
    }
  }
  return url;
}

function normalizeResult(raw) {
  if (!raw || typeof raw !== "object" || !raw.video_id) return null;
  const match = raw.match;
  return {
    video_id: String(raw.video_id),
    title: raw.title ? String(raw.title) : "Untitled video",
    channel: raw.channel ? String(raw.channel) : "Unknown channel",
    views: Number.isFinite(Number(raw.views)) ? Number(raw.views) : null,
    ocr_text: raw.ocr_text ? String(raw.ocr_text) : "",
    score: Number.isFinite(Number(raw.score)) ? Number(raw.score) : null,
    outlier_score: Number.isFinite(Number(raw.outlier_score))
      ? Number(raw.outlier_score)
      : null,
    match: match === "visual" || match === "text" || match === "both" ? match : null,
  };
}

function normalizePayload(payload) {
  const rows = Array.isArray(payload?.results) ? payload.results : [];
  return { results: rows.map(normalizeResult).filter(Boolean) };
}

async function request(path, params, signal) {
  const url = apiUrl(path, params);
  let response;
  try {
    response = await fetch(url, {
      method: "GET",
      headers: { Accept: "application/json" },
      signal,
    });
  } catch (cause) {
    if (cause?.name === "AbortError") throw cause;
    throw new SearchApiError("Could not reach the search API.", { cause });
  }

  if (!response.ok) {
    throw new SearchApiError(`Search API returned ${response.status}.`, {
      status: response.status,
    });
  }

  let payload;
  try {
    payload = await response.json();
  } catch (cause) {
    throw new SearchApiError("Search API returned invalid JSON.", { cause });
  }

  return normalizePayload(payload);
}

/**
 * @param {string} query
 * @param {{ limit?: number, sort?: "match" | "outlier", signal?: AbortSignal }} [options]
 */
export async function searchThumbnails(query, options = {}) {
  const limit = options.limit ?? config.defaultLimit;
  const q = String(query || "").trim();
  if (!q) return { results: [] };

  if (isMockMode()) {
    return mockSearch(q, { limit, sort: options.sort, signal: options.signal });
  }

  return request(
    "/api/search",
    { q, limit, sort: options.sort },
    options.signal,
  );
}

/**
 * @param {string} videoId
 * @param {{ limit?: number, sort?: "match" | "outlier", signal?: AbortSignal }} [options]
 */
export async function searchSimilar(videoId, options = {}) {
  const limit = options.limit ?? config.defaultLimit;
  const id = String(videoId || "").trim();
  if (!id) return { results: [] };

  if (isMockMode()) {
    return mockSimilar(id, { limit, sort: options.sort, signal: options.signal });
  }

  return request(
    "/api/similar",
    { video_id: id, limit, sort: options.sort },
    options.signal,
  );
}

export function thumbnailUrl(videoId) {
  return `https://i.ytimg.com/vi/${encodeURIComponent(videoId)}/hqdefault.jpg`;
}

export function watchUrl(videoId) {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
}
