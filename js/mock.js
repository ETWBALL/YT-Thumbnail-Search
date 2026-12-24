/**
 * Fixture search used when config.mode !== "live".
 * Real YouTube video IDs so thumbnails load from i.ytimg.com.
 *
 * Review queries:
 *   simulate error   first-page error state
 *   expire cursor    first next-page request returns an expired cursor
 *   xyzzy            empty results
 */

import { config } from "./config.js";
import { MOCK_CATALOG } from "./mock-catalog.js";
class MockExpiredError extends Error {
  constructor(message = "Search expired. Restarting from the results already shown.") {
    super(message);
    this.name = "SearchExpiredError";
    this.code = "search_expired";
    this.status = 410;
  }
}

const STOPWORDS = new Set([
  "a", "an", "the", "of", "and", "or", "in", "on", "with", "from", "to", "for",
]);

const sessions = new Map();
const expireSessions = new Set();

function tokenize(text) {
  return String(text || "")
    .toLowerCase()
    .replace(/[^a-z0-9$+\- ]+/g, " ")
    .split(/\s+/)
    .filter((token) => token && !STOPWORDS.has(token));
}

function delay(ms, signal) {
  return new Promise((resolve, reject) => {
    const timer = setTimeout(resolve, ms);
    if (!signal) return;
    const onAbort = () => {
      clearTimeout(timer);
      reject(Object.assign(new Error("Aborted"), { name: "AbortError" }));
    };
    if (signal.aborted) {
      onAbort();
      return;
    }
    signal.addEventListener("abort", onAbort, { once: true });
  });
}

function encodeCursor(payload) {
  return btoa(JSON.stringify(payload));
}

function decodeCursor(cursor) {
  try {
    return JSON.parse(atob(cursor));
  } catch {
    return null;
  }
}

function includesToken(hay, token) {
  const escaped = token.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
  return new RegExp(`(^|[^a-z0-9])${escaped}(?=$|[^a-z0-9])`, "i").test(String(hay || ""));
}

function scoreItem(item, tokens, query) {
  if (/^expire cursor$/i.test(query.trim())) {
    return {
      match: "visual",
      match_reasons: ["image", "title"],
      matched_terms: ["expire", "cursor"],
      score: 0.7,
    };
  }
  if (!tokens.length) return null;

  const reasons = [];
  const matched = [];
  const fields = [
    ["image", `${item.tags.join(" ")} ${item.caption}`],
    ["ocr", item.ocr_text],
    ["caption", item.caption],
    ["label", item.labels.join(" ")],
    ["title", item.title],
  ];

  for (const token of tokens) {
    let hit = false;
    for (const [reason, hay] of fields) {
      if (includesToken(hay, token)) {
        hit = true;
        if (!reasons.includes(reason)) reasons.push(reason);
      }
    }
    if (hit) matched.push(token);
  }

  if (!reasons.length || matched.length < tokens.length) return null;

  const visual = reasons.includes("image") || reasons.includes("label") || reasons.includes("caption");
  const text = reasons.includes("ocr") || reasons.includes("title");
  const match = visual && text ? "both" : text ? "text" : "visual";
  const score = Math.min(0.99, 0.42 + matched.length * 0.08 + reasons.length * 0.04);
  return { match, match_reasons: reasons, matched_terms: matched, score };
}

function toResult(item, extra, rerank) {
  const result = {
    video_id: item.video_id,
    title: item.title,
    channel: item.channel,
    views: item.views,
    ocr_text: item.ocr_text,
    outlier_score: item.outlier_score,
    score: extra.score,
    match: extra.match,
    match_reasons: extra.match_reasons,
    matched_terms: extra.matched_terms,
    caption: item.caption,
    labels: item.labels,
  };
  if (rerank) {
    const reasonBoost = (extra.match_reasons?.length || 0) * 0.04;
    result.rerank_score = Math.min(
      0.99,
      0.35 + (item.outlier_score || 0) / 20 + reasonBoost + (extra.score || 0) * 0.2,
    );
    result.rerank_reason = extra.match_reasons?.includes("ocr")
      ? "OCR text and thumbnail cues both support this query."
      : "Thumbnail labels and visual cues support this query.";
  }
  return result;
}

function applySort(results, sort, rerank) {
  const copy = [...results];
  if (rerank) {
    copy.sort((a, b) => (b.rerank_score || 0) - (a.rerank_score || 0));
    return copy;
  }
  if (sort === "outlier") {
    copy.sort((a, b) => (b.outlier_score || 0) - (a.outlier_score || 0));
    return copy;
  }
  copy.sort((a, b) => (b.score || 0) - (a.score || 0));
  return copy;
}

function pageFromSession(session, { cursor, exclude, limit }) {
  let offset = 0;
  if (cursor) {
    const decoded = decodeCursor(cursor);
    if (!decoded || decoded.sid !== session.id) {
      throw new MockExpiredError("Search cursor is invalid.");
    }
    offset = Number(decoded.offset) || 0;
  }

  const blocked = new Set(exclude || []);
  const slice = [];
  let index = cursor ? offset : 0;
  for (; index < session.results.length && slice.length < limit; index += 1) {
    const item = session.results[index];
    if (!blocked.has(item.video_id)) slice.push(item);
  }
  const next_cursor =
    index < session.results.length
      ? encodeCursor({ sid: session.id, offset: index })
      : null;

  return {
    search_id: session.id,
    next_cursor,
    results: slice,
  };
}

function newSession(results) {
  const id = `mock-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`;
  const session = { id, results };
  sessions.set(id, session);
  return session;
}

function sessionFromCursor(cursor) {
  const decoded = decodeCursor(cursor);
  if (!decoded?.sid || !sessions.has(decoded.sid)) {
    throw new MockExpiredError("Search cursor is invalid.");
  }
  return sessions.get(decoded.sid);
}

export async function mockSearch(query, options = {}) {
  const rerank = Boolean(options.rerank);
  await delay(rerank ? config.mockRerankDelayMs : config.mockDelayMs, options.signal);

  const q = String(query || "").trim();
  if (/^simulate error$/i.test(q) && !options.cursor && !options.exclude?.length) {
    throw new Error("Search failed. The mock API was asked to simulate an error.");
  }

  if (options.cursor) {
    const session = sessionFromCursor(options.cursor);
    if (expireSessions.has(session.id)) {
      expireSessions.delete(session.id);
      throw new MockExpiredError();
    }
    return pageFromSession(session, options);
  }

  const tokens = tokenize(q);
  const ranked = [];
  for (const item of MOCK_CATALOG) {
    const scored = scoreItem(item, tokens, q);
    if (scored) ranked.push(toResult(item, scored, rerank));
  }

  const session = newSession(applySort(ranked, options.sort, rerank));
  if (/^expire cursor$/i.test(q) && !options.exclude?.length) {
    expireSessions.add(session.id);
  }
  return pageFromSession(session, { ...options, cursor: null });
}

export async function mockSimilar(videoId, options = {}) {
  const rerank = Boolean(options.rerank);
  await delay(rerank ? config.mockRerankDelayMs : config.mockDelayMs, options.signal);

  if (options.cursor) {
    const session = sessionFromCursor(options.cursor);
    return pageFromSession(session, options);
  }

  const source = MOCK_CATALOG.find((item) => item.video_id === videoId);
  if (!source) return { search_id: null, next_cursor: null, results: [] };

  const sourceTags = new Set([...source.tags, ...source.labels]);
  const ranked = MOCK_CATALOG.filter((item) => item.video_id !== videoId)
    .map((item) => {
      const overlap = [...item.tags, ...item.labels].filter((tag) => sourceTags.has(tag)).length;
      if (!overlap) return null;
      return toResult(
        item,
        {
          match: "visual",
          match_reasons: ["image", "label"],
          matched_terms: [],
          score: Math.min(0.98, 0.5 + overlap * 0.08),
        },
        rerank,
      );
    })
    .filter(Boolean);

  const session = newSession(applySort(ranked, options.sort, rerank));
  return pageFromSession(session, { ...options, cursor: null });
}

export function mockCatalogItem(videoId) {
  return MOCK_CATALOG.find((item) => item.video_id === videoId) || null;
}
