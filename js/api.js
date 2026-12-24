/**
 * Search API client.
 *
 * This is the only module the UI uses to talk to search. Mock fixtures live
 * behind the same functions so the page can be reviewed before the backend
 * lands. Flip `config.mode` to `"live"` (or open `?mode=live`) to hit HTTP.
 *
 * Expected contract
 * -----------------
 * GET {apiBase}/api/search?q=<query>&limit=36&sort=match|outlier&rerank=true|false&cursor=<opaque>&curiosity_type=<slugs>&scroll_stopper=<slugs>
 * GET {apiBase}/api/similar?video_id=<id>&limit=36&sort=match|outlier&rerank=true|false&cursor=<opaque>&curiosity_type=<slugs>&scroll_stopper=<slugs>
 *
 * curiosity_type and scroll_stopper are optional comma-separated slug lists.
 * Omit a param when that group has no selection. Within a group, selected
 * values match ANY result tag. Across the two groups, a result must match ALL.
 * Send the same filter params on the first request, later cursor requests,
 * and exclude fallback requests.
 *
 * First request omits cursor. Later pages send the opaque next_cursor from the
 * previous response. If the search expired or the cursor is invalid, retry the
 * same endpoint without cursor and with exclude=<comma-separated video ids>.
 *
 * Cursor expiry:
 *   HTTP 410, or HTTP 400 with { "error": "search_expired" }
 *   (also accept error "invalid_cursor")
 *
 * Response shape (both endpoints):
 * {
 *   "search_id": "...",
 *   "next_cursor": "..." | null,
 *   "results": [
 *     {
 *       "video_id": "86hXlxEx6Xw",
 *       "title": "Video title",
 *       "channel": "Channel name",
 *       "views": 1234567,
 *       "ocr_text": "BEFORE AFTER",
 *       "score": 0.91,
 *       "outlier_score": 3.2,
 *       "match": "visual" | "text" | "both",   // legacy, optional
 *       "match_reasons": ["image" | "ocr" | "caption" | "label" | "title"],
 *       "matched_terms": ["before", "after"],
 *       "caption": "...",
 *       "labels": ["before/after split"],
 *       "rerank_score": 0.87,
 *       "rerank_reason": "...",                // optional
 *       "curiosity_types": ["transformation"], // slugs, may be empty
 *       "scroll_stoppers": ["face", "money"]   // slugs, may be empty
 *     }
 *   ]
 * }
 *
 * Backward compatible: a response with only `results` and the legacy `match`
 * field still renders. Missing next_cursor is treated as the last page.
 */

import { config, isMockMode } from "./config.js";
import { mockSearch, mockSimilar } from "./mock.js";

const MATCH_REASONS = new Set(["image", "ocr", "caption", "label", "title"]);

export class SearchApiError extends Error {
  constructor(message, { status, cause, code } = {}) {
    super(message);
    this.name = "SearchApiError";
    this.status = status;
    this.cause = cause;
    this.code = code;
  }
}

export class SearchExpiredError extends SearchApiError {
  constructor(message = "Search expired. Restarting from the results already shown.") {
    super(message, { status: 410, code: "search_expired" });
    this.name = "SearchExpiredError";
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

function reasonsFromLegacy(match) {
  if (match === "visual") return ["image"];
  if (match === "text") return ["ocr"];
  if (match === "both") return ["image", "ocr"];
  return [];
}

function normalizeReasons(raw, match) {
  const fromApi = Array.isArray(raw)
    ? raw.map((item) => String(item)).filter((item) => MATCH_REASONS.has(item))
    : [];
  if (fromApi.length) return [...new Set(fromApi)];
  return reasonsFromLegacy(match);
}

function normalizeResult(raw) {
  if (!raw || typeof raw !== "object" || !raw.video_id) return null;
  const match = raw.match;
  const legacy = match === "visual" || match === "text" || match === "both" ? match : null;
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
    match: legacy,
    match_reasons: normalizeReasons(raw.match_reasons, legacy),
    matched_terms: Array.isArray(raw.matched_terms)
      ? raw.matched_terms.map((term) => String(term)).filter(Boolean)
      : [],
    caption: raw.caption ? String(raw.caption) : "",
    labels: Array.isArray(raw.labels)
      ? raw.labels.map((label) => String(label)).filter(Boolean)
      : [],
    rerank_score: Number.isFinite(Number(raw.rerank_score))
      ? Number(raw.rerank_score)
      : null,
    rerank_reason: raw.rerank_reason ? String(raw.rerank_reason) : "",
    curiosity_types: normalizeSlugs(raw.curiosity_types),
    scroll_stoppers: normalizeSlugs(raw.scroll_stoppers),
  };
}

function normalizeSlugs(raw) {
  if (!Array.isArray(raw)) return [];
  return [...new Set(raw.map((item) => String(item).trim().toLowerCase()).filter(Boolean))];
}

function normalizePayload(payload) {
  const rows = Array.isArray(payload?.results) ? payload.results : [];
  const next = payload?.next_cursor;
  return {
    search_id: payload?.search_id ? String(payload.search_id) : null,
    next_cursor: next == null || next === "" ? null : String(next),
    results: rows.map(normalizeResult).filter(Boolean),
  };
}

function isExpiredPayload(status, payload) {
  if (status === 410) return true;
  const code = payload?.error || payload?.code;
  return status === 400 && (code === "search_expired" || code === "invalid_cursor");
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

  let payload = null;
  try {
    payload = await response.json();
  } catch (cause) {
    if (!response.ok) {
      throw new SearchApiError(`Search API returned ${response.status}.`, {
        status: response.status,
        cause,
      });
    }
    throw new SearchApiError("Search API returned invalid JSON.", { cause });
  }

  if (!response.ok) {
    if (isExpiredPayload(response.status, payload)) {
      throw new SearchExpiredError();
    }
    throw new SearchApiError(`Search API returned ${response.status}.`, {
      status: response.status,
    });
  }

  return normalizePayload(payload);
}

function pageParams(options) {
  const params = {
    limit: options.limit ?? config.defaultLimit,
    sort: options.sort || "match",
    rerank: options.rerank ? "true" : "false",
  };
  if (options.cursor) params.cursor = options.cursor;
  if (options.exclude?.length) params.exclude = options.exclude.join(",");
  const curiosity = joinSlugs(options.curiosity_type);
  const stoppers = joinSlugs(options.scroll_stopper);
  if (curiosity) params.curiosity_type = curiosity;
  if (stoppers) params.scroll_stopper = stoppers;
  return params;
}

function joinSlugs(value) {
  const list = Array.isArray(value)
    ? value
    : String(value || "")
        .split(",")
        .map((item) => item.trim());
  const slugs = [...new Set(list.map((item) => String(item).trim().toLowerCase()).filter(Boolean))];
  return slugs.join(",");
}

/**
 * @param {string} query
 * @param {{ limit?: number, sort?: "match" | "outlier", rerank?: boolean, cursor?: string, exclude?: string[], curiosity_type?: string[] | string, scroll_stopper?: string[] | string, signal?: AbortSignal }} [options]
 */
export async function searchThumbnails(query, options = {}) {
  const q = String(query || "").trim();
  if (!q) return { search_id: null, next_cursor: null, results: [] };

  if (isMockMode()) {
    try {
      return normalizePayload(
        await mockSearch(q, { ...options, limit: options.limit ?? config.defaultLimit }),
      );
    } catch (error) {
      if (error?.name === "SearchExpiredError") throw new SearchExpiredError(error.message);
      throw error;
    }
  }

  return request("/api/search", { q, ...pageParams(options) }, options.signal);
}

/**
 * @param {string} videoId
 * @param {{ limit?: number, sort?: "match" | "outlier", rerank?: boolean, cursor?: string, exclude?: string[], curiosity_type?: string[] | string, scroll_stopper?: string[] | string, signal?: AbortSignal }} [options]
 */
export async function searchSimilar(videoId, options = {}) {
  const id = String(videoId || "").trim();
  if (!id) return { search_id: null, next_cursor: null, results: [] };

  if (isMockMode()) {
    try {
      return normalizePayload(
        await mockSimilar(id, { ...options, limit: options.limit ?? config.defaultLimit }),
      );
    } catch (error) {
      if (error?.name === "SearchExpiredError") throw new SearchExpiredError(error.message);
      throw error;
    }
  }

  return request(
    "/api/similar",
    { video_id: id, ...pageParams(options) },
    options.signal,
  );
}

export function thumbnailUrl(videoId) {
  return `https://i.ytimg.com/vi/${encodeURIComponent(videoId)}/hqdefault.jpg`;
}

export function watchUrl(videoId) {
  return `https://www.youtube.com/watch?v=${encodeURIComponent(videoId)}`;
}
