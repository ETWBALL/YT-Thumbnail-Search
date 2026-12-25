/**
 * Browser-only persistence for recents, saved groups, and the details switch.
 * Nothing here is sent to the backend or R2.
 */

const RECENT_KEY = "thumbnailSearch.recentSearches";
const SAVED_KEY = "thumbnailSearch.savedGroups";
const DETAILS_KEY = "thumbnailSearch.showTechnicalDetails";
const RECENT_LIMIT = 20;

function readJson(key, fallback) {
  try {
    const raw = window.localStorage.getItem(key);
    if (!raw) return fallback;
    return JSON.parse(raw);
  } catch {
    return fallback;
  }
}

function writeJson(key, value) {
  try {
    window.localStorage.setItem(key, JSON.stringify(value));
  } catch {
    // Quota or private mode: keep the in-memory UI working.
  }
}

export function loadRecentSearches() {
  const rows = readJson(RECENT_KEY, []);
  return Array.isArray(rows) ? rows.slice(0, RECENT_LIMIT) : [];
}

export function saveRecentSearch(entry) {
  const next = {
    id: entry.id || `${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 8)}`,
    type: entry.type,
    label: entry.label || "",
    query: entry.query || "",
    videoId: entry.videoId || "",
    title: entry.title || "",
    channelId: entry.channelId || "",
    channelName: entry.channelName || "",
    preview: entry.preview || "",
    createdAt: Date.now(),
  };
  const existing = loadRecentSearches().filter((item) => recentKey(item) !== recentKey(next));
  const rows = [next, ...existing].slice(0, RECENT_LIMIT);
  writeJson(RECENT_KEY, rows);
  return rows;
}

function recentKey(entry) {
  if (entry.type === "similar") return `similar:${entry.videoId}`;
  if (entry.type === "channel") return `channel:${entry.channelId}`;
  if (entry.type === "image") return `image:${entry.label}`;
  return `text:${String(entry.query || "").trim().toLowerCase()}`;
}

export function removeRecentSearch(id) {
  const rows = loadRecentSearches().filter((item) => item.id !== id);
  writeJson(RECENT_KEY, rows);
  return rows;
}

export function clearRecentSearches() {
  writeJson(RECENT_KEY, []);
  return [];
}

function emptySaved() {
  return { groups: [] };
}

export function loadSaved() {
  const payload = readJson(SAVED_KEY, emptySaved());
  const groups = Array.isArray(payload?.groups) ? payload.groups : [];
  return {
    groups: groups.map((group) => ({
      id: String(group.id),
      name: String(group.name || "Untitled group"),
      updatedAt: Number(group.updatedAt) || 0,
      items: Array.isArray(group.items) ? group.items : [],
    })),
  };
}

function writeSaved(saved) {
  writeJson(SAVED_KEY, saved);
  return saved;
}

export function createGroup(name) {
  const saved = loadSaved();
  const group = {
    id: `g-${Date.now().toString(36)}-${Math.random().toString(36).slice(2, 6)}`,
    name: String(name || "").trim() || "Untitled group",
    updatedAt: Date.now(),
    items: [],
  };
  saved.groups.unshift(group);
  return writeSaved(saved);
}

export function renameGroup(groupId, name) {
  const saved = loadSaved();
  const group = saved.groups.find((item) => item.id === groupId);
  if (group) {
    group.name = String(name || "").trim() || group.name;
    group.updatedAt = Date.now();
  }
  return writeSaved(saved);
}

export function deleteGroup(groupId) {
  const saved = loadSaved();
  saved.groups = saved.groups.filter((group) => group.id !== groupId);
  return writeSaved(saved);
}

export function saveThumbnailToGroup(groupId, result) {
  const saved = loadSaved();
  const group = saved.groups.find((item) => item.id === groupId);
  if (!group || !result?.video_id) return saved;
  if (!group.items.some((item) => item.video_id === result.video_id)) {
    group.items.unshift(snapshotResult(result));
    group.updatedAt = Date.now();
  }
  return writeSaved(saved);
}

export function removeThumbnailFromGroup(groupId, videoId) {
  const saved = loadSaved();
  const group = saved.groups.find((item) => item.id === groupId);
  if (group) {
    group.items = group.items.filter((item) => item.video_id !== videoId);
    group.updatedAt = Date.now();
  }
  return writeSaved(saved);
}

export function groupsForVideo(videoId) {
  return loadSaved().groups.filter((group) =>
    group.items.some((item) => item.video_id === videoId),
  );
}

export function snapshotResult(result) {
  return {
    video_id: result.video_id,
    title: result.title || "Untitled video",
    channel: result.channel || "Unknown channel",
    channel_id: result.channel_id || "",
    views: result.views ?? null,
    upload_date: result.upload_date || "",
    ocr_text: result.ocr_text || "",
    outlier_score: result.outlier_score ?? null,
    caption: result.caption || "",
    labels: result.labels || [],
    curiosity_types: result.curiosity_types || [],
    scroll_stoppers: result.scroll_stoppers || [],
    match_reasons: result.match_reasons || [],
    matched_terms: result.matched_terms || [],
    is_short: result.is_short ?? null,
  };
}

export function loadShowTechnicalDetails() {
  try {
    return window.localStorage.getItem(DETAILS_KEY) === "1";
  } catch {
    return false;
  }
}

export function saveShowTechnicalDetails(enabled) {
  try {
    window.localStorage.setItem(DETAILS_KEY, enabled ? "1" : "0");
  } catch {
    // Ignore storage failures.
  }
}
