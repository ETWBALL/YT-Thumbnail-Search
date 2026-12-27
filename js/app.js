import { config } from "./config.js";
import {
  SearchExpiredError,
  searchByCursor,
  searchByImage,
  searchChannel,
  searchSimilar,
  searchThumbnails,
  thumbnailUrl,
  watchUrl,
} from "./api.js";
import {
  FILTER_GROUPS,
  knownValues,
  parseSlugList,
  tagLabel,
} from "./tag-config.js";
import {
  clearRecentSearches,
  createGroup,
  deleteGroup,
  groupsForVideo,
  loadFeedbackLog,
  loadRecentSearches,
  loadSaved,
  logFeedback,
  loadShowTechnicalDetails,
  removeRecentSearch,
  removeThumbnailFromGroup,
  renameGroup,
  saveRecentSearch,
  saveShowTechnicalDetails,
  saveThumbnailToGroup,
} from "./storage.js";

const form = document.getElementById("search-form");
const input = document.getElementById("search-input");
const chips = document.getElementById("example-chips");
const grid = document.getElementById("results-grid");
const statusEl = document.getElementById("status");
const toolbar = document.getElementById("toolbar");
const resultMeta = document.getElementById("result-meta");
const channelNote = document.getElementById("channel-note");
const sortSelect = document.getElementById("sort-select");
const rerankToggle = document.getElementById("rerank-toggle");
const rerankNote = document.getElementById("rerank-note");
const rerankLabel = document.querySelector(".rerank");
const diversifyLabel = document.getElementById("diversify-label");
const diversifyToggle = document.getElementById("diversify-toggle");
const similarityLabel = document.getElementById("similarity-label");
const similarityRange = document.getElementById("similarity-range");
const similarityValue = document.getElementById("similarity-value");
const pager = document.getElementById("pager");
const pageStatus = document.getElementById("page-status");
const loadMoreBtn = document.getElementById("load-more");
const retryBtn = document.getElementById("retry-page");
const endNote = document.getElementById("end-note");
const sentinel = document.getElementById("scroll-sentinel");
const dialog = document.getElementById("detail-dialog");
const detailImage = document.getElementById("detail-image");
const detailTitle = document.getElementById("detail-title");
const detailChannel = document.getElementById("detail-channel");
const detailViews = document.getElementById("detail-views");
const detailOcr = document.getElementById("detail-ocr");
const detailMatch = document.getElementById("detail-match");
const detailCaption = document.getElementById("detail-caption");
const detailLabels = document.getElementById("detail-labels");
const detailRerank = document.getElementById("detail-rerank");
const detailOutlier = document.getElementById("detail-outlier");
const detailCaptionWrap = document.getElementById("detail-caption-wrap");
const detailLabelsWrap = document.getElementById("detail-labels-wrap");
const detailRerankWrap = document.getElementById("detail-rerank-wrap");
const detailCuriosityWrap = document.getElementById("detail-curiosity-wrap");
const detailStoppersWrap = document.getElementById("detail-stoppers-wrap");
const detailOutlierWrap = document.getElementById("detail-outlier-wrap");
const detailCuriosity = document.getElementById("detail-curiosity");
const detailStoppers = document.getElementById("detail-stoppers");
const detailTechToggle = document.getElementById("detail-tech-toggle");
const detailTechnical = document.getElementById("detail-technical");
const filtersToggle = document.getElementById("filters-toggle");
const filtersPanel = document.getElementById("filters-panel");
const filterCount = document.getElementById("filter-count");
const clearFiltersBtn = document.getElementById("clear-filters");
const imageInput = document.getElementById("image-input");
const uploadError = document.getElementById("upload-error");
const uploadPreview = document.getElementById("upload-preview");
const uploadPreviewImage = document.getElementById("upload-preview-image");
const uploadPreviewName = document.getElementById("upload-preview-name");
const uploadClear = document.getElementById("upload-clear");
const dropOverlay = document.getElementById("drop-overlay");
const thumbMenu = document.getElementById("thumb-menu");
const thumbMenuWatch = document.getElementById("thumb-menu-watch");
const recentPanel = document.getElementById("recent-panel");
const recentList = document.getElementById("recent-list");
const recentClear = document.getElementById("recent-clear");
const savedToggle = document.getElementById("saved-toggle");
const savedShell = document.getElementById("saved-shell");
const savedTitle = document.getElementById("saved-title");
const savedBack = document.getElementById("saved-back");
const feedbackExport = document.getElementById("feedback-export");
const savedGroups = document.getElementById("saved-groups");
const savedGrid = document.getElementById("saved-grid");
const resultsShell = document.getElementById("results-shell");
const saveDialog = document.getElementById("save-dialog");
const saveTitle = document.getElementById("save-title");
const saveGroups = document.getElementById("save-groups");
const saveNewGroup = document.getElementById("save-new-group");
const saveForm = document.getElementById("save-form");

const MAX_IMAGE_BYTES = 8 * 1024 * 1024;
const ALLOWED_IMAGE_TYPES = {
  "image/jpeg": [".jpg", ".jpeg"],
  "image/png": [".png"],
  "image/webp": [".webp"],
};

const REASON_LABELS = {
  image: "Image",
  ocr: "OCR text",
  caption: "Caption",
  label: "Label",
  title: "Title",
};

const SEARCH_SORTS = [
  ["match", "Best match"],
  ["blend", "Best outliers (relevance + performance)"],
  ["outlier", "Outlier score only"],
];

const RANGE_FILTERS = [
  ["min_outlier", "Min outlier (x)", "number", "0.5"],
  ["max_outlier", "Max outlier (x)", "number", "0.5"],
  ["min_views", "Min views", "number", "1000"],
  ["max_views", "Max views", "number", "1000"],
  ["min_subscribers", "Min subscribers", "number", "1000"],
  ["max_subscribers", "Max subscribers", "number", "1000"],
  ["published_after", "Published after", "date", ""],
  ["published_before", "Published before", "date", ""],
  ["min_duration", "Min duration (sec)", "number", "30"],
  ["max_duration", "Max duration (sec)", "number", "30"],
  ["language", "Language (e.g. en)", "text", ""],
];
const CHANNEL_SORTS = [
  ["newest", "Newest"],
  ["views", "Views"],
  ["outlier", "Outlier score"],
];

const state = {
  query: "",
  similarId: "",
  similarTitle: "",
  imageSearch: false,
  imageFile: null,
  imageUrl: "",
  imagePreview: "",
  channelId: "",
  channelName: "",
  channelHandle: "",
  sort: "match",
  rerank: false,
  filtersOpen: false,
  curiosityType: [],
  scrollStopper: [],
  isShort: "",
  rangeFilters: {},
  diversify: false,
  minSimilarity: 0,
  moreLike: [],
  lessLike: [],
  results: [],
  seen: new Set(),
  searchId: null,
  nextCursor: null,
  loading: false,
  loadingMore: false,
  pageError: false,
  abort: null,
  menuResult: null,
  pendingSave: null,
  savedOpen: false,
  openGroupId: "",
  showTechnical: loadShowTechnicalDetails(),
};

detailTechToggle.checked = state.showTechnical;

const observer = new IntersectionObserver(
  (entries) => {
    if (entries.some((entry) => entry.isIntersecting)) loadMore();
  },
  { rootMargin: "800px" },
);
observer.observe(sentinel);

function formatViews(views) {
  if (views == null) return "";
  if (views >= 1_000_000_000) return `${(views / 1_000_000_000).toFixed(1)}B views`;
  if (views >= 1_000_000) return `${(views / 1_000_000).toFixed(1)}M views`;
  if (views >= 1_000) return `${(views / 1_000).toFixed(1)}K views`;
  return `${views} views`;
}

function escapeHtml(value) {
  return String(value)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function escapeRegExp(value) {
  return value.replace(/[.*+?^${}()|[\]\\]/g, "\\$&");
}

function highlightTerms(text, terms) {
  const escaped = escapeHtml(text);
  const unique = [...new Set((terms || []).map((term) => String(term).trim()).filter(Boolean))]
    .sort((a, b) => b.length - a.length);
  if (!unique.length) return escaped;
  const pattern = unique.map((term) => escapeRegExp(escapeHtml(term))).join("|");
  return escaped.replace(
    new RegExp(`(^|[^A-Za-z0-9])(${pattern})(?=$|[^A-Za-z0-9])`, "gi"),
    "$1<mark>$2</mark>",
  );
}

function highlightSource(result) {
  if (result.matched_terms?.length) return result.matched_terms;
  return state.query
    .toLowerCase()
    .replace(/[^a-z0-9$+\- ]+/g, " ")
    .split(/\s+/)
    .filter((token) => token.length > 1);
}

function reasonLabels(result) {
  return (result.match_reasons || []).map((reason) => REASON_LABELS[reason]).filter(Boolean);
}

function setStatus(message, kind = "") {
  if (!message) {
    statusEl.hidden = true;
    statusEl.textContent = "";
    statusEl.className = "status";
    return;
  }
  statusEl.hidden = false;
  statusEl.className = `status ${kind}`.trim();
  statusEl.textContent = message;
}

function searchActive() {
  return Boolean(state.query || state.similarId || state.imageSearch || state.channelId);
}

function writeUrl() {
  const url = new URL(window.location.href);
  url.searchParams.delete("q");
  url.searchParams.delete("similar");
  url.searchParams.delete("channel");
  url.searchParams.delete("saved");
  if (state.savedOpen) url.searchParams.set("saved", "1");
  else if (state.channelId) url.searchParams.set("channel", state.channelId);
  else if (state.similarId) url.searchParams.set("similar", state.similarId);
  else if (state.query) url.searchParams.set("q", state.query);
  if (state.channelId ? state.sort !== "newest" : state.sort !== "match") {
    url.searchParams.set("sort", state.sort);
  } else url.searchParams.delete("sort");
  if (state.rerank && !state.channelId) url.searchParams.set("rerank", "1");
  else url.searchParams.delete("rerank");
  writeFilterParam(url, "curiosity_type", state.curiosityType);
  writeFilterParam(url, "scroll_stopper", state.scrollStopper);
  if (state.isShort) url.searchParams.set("is_short", state.isShort);
  else url.searchParams.delete("is_short");
  for (const [key] of RANGE_FILTERS) {
    if (state.rangeFilters[key]) url.searchParams.set(key, state.rangeFilters[key]);
    else url.searchParams.delete(key);
  }
  history.replaceState(null, "", url);
}

function writeFilterParam(url, key, values) {
  if (values.length) url.searchParams.set(key, values.join(","));
  else url.searchParams.delete(key);
}

function activeFilterCount() {
  return (
    state.curiosityType.length +
    state.scrollStopper.length +
    (state.isShort ? 1 : 0) +
    Object.values(state.rangeFilters).filter(Boolean).length
  );
}

function selectedFor(param) {
  return param === "curiosity_type" ? state.curiosityType : state.scrollStopper;
}

function syncSortOptions() {
  const options = state.channelId ? CHANNEL_SORTS : SEARCH_SORTS;
  const allowed = new Set(options.map(([value]) => value));
  if (!allowed.has(state.sort)) state.sort = state.channelId ? "newest" : "match";
  sortSelect.innerHTML = options
    .map(([value, label]) => `<option value="${value}">${label}</option>`)
    .join("");
  sortSelect.value = state.sort;
  const similarityMode = Boolean(state.imageSearch || state.similarId);
  rerankLabel.hidden = Boolean(state.channelId) || similarityMode;
  rerankNote.hidden = Boolean(state.channelId) || similarityMode || !state.rerank;
  diversifyLabel.hidden = !similarityMode;
  similarityLabel.hidden = !similarityMode;
  diversifyToggle.checked = state.diversify;
  similarityRange.value = String(Math.round(state.minSimilarity * 100));
  similarityValue.textContent = state.minSimilarity
    ? `${Math.round(state.minSimilarity * 100)}%+`
    : "Any";
}

function renderFilterPanel() {
  filtersPanel.innerHTML = "";
  const shorts = document.createElement("section");
  shorts.className = "filter-group";
  shorts.innerHTML = `
    <h2>Video type</h2>
    <p class="filter-hint">Show every video, Shorts only, or normal videos only.</p>
  `;
  const shortOptions = document.createElement("div");
  shortOptions.className = "filter-options";
  for (const [value, label] of [
    ["", "All"],
    ["true", "Shorts only"],
    ["false", "Normal videos only"],
  ]) {
    const chip = document.createElement("button");
    chip.type = "button";
    chip.className = "filter-chip";
    chip.dataset.short = value;
    chip.textContent = label;
    chip.setAttribute("aria-pressed", state.isShort === value ? "true" : "false");
    shortOptions.appendChild(chip);
  }
  shorts.appendChild(shortOptions);
  filtersPanel.appendChild(shorts);

  for (const group of FILTER_GROUPS) {
    const section = document.createElement("section");
    section.className = "filter-group";
    const heading = document.createElement("h2");
    heading.textContent = group.label;
    const hint = document.createElement("p");
    hint.className = "filter-hint";
    hint.textContent = group.hint;
    const options = document.createElement("div");
    options.className = "filter-options";
    const selected = new Set(selectedFor(group.param));
    for (const option of group.options) {
      const chip = document.createElement("button");
      chip.type = "button";
      chip.className = "filter-chip";
      chip.dataset.param = group.param;
      chip.dataset.value = option.value;
      chip.textContent = option.label;
      chip.setAttribute("aria-pressed", selected.has(option.value) ? "true" : "false");
      if (option.description) chip.title = option.description;
      options.appendChild(chip);
    }
    section.append(heading, hint, options);
    filtersPanel.appendChild(section);
  }

  const ranges = document.createElement("section");
  ranges.className = "filter-group";
  ranges.innerHTML = `
    <h2>Performance and metadata</h2>
    <p class="filter-hint">Narrow by outlier score, views, channel size, date, duration, or language. Changes apply immediately.</p>
  `;
  const grid = document.createElement("div");
  grid.className = "filter-ranges";
  for (const [key, label, type, step] of RANGE_FILTERS) {
    const wrap = document.createElement("label");
    wrap.className = "filter-range";
    const caption = document.createElement("span");
    caption.textContent = label;
    const field = document.createElement("input");
    field.type = type;
    field.dataset.rangeFilter = key;
    if (step) field.step = step;
    if (type === "number") field.min = "0";
    field.value = state.rangeFilters[key] || "";
    wrap.append(caption, field);
    grid.appendChild(wrap);
  }
  ranges.appendChild(grid);
  filtersPanel.appendChild(ranges);
  syncFilterControls();
}

function syncFilterControls() {
  const count = activeFilterCount();
  filterCount.hidden = count === 0;
  filterCount.textContent = String(count);
  clearFiltersBtn.hidden = count === 0;
  filtersToggle.setAttribute("aria-expanded", state.filtersOpen ? "true" : "false");
  filtersPanel.hidden = !state.filtersOpen || !searchActive();
  for (const chip of filtersPanel.querySelectorAll(".filter-chip[data-param]")) {
    const selected = selectedFor(chip.dataset.param);
    chip.setAttribute("aria-pressed", selected.includes(chip.dataset.value) ? "true" : "false");
  }
  for (const chip of filtersPanel.querySelectorAll(".filter-chip[data-short]")) {
    chip.setAttribute("aria-pressed", chip.dataset.short === state.isShort ? "true" : "false");
  }
}

function setFiltersOpen(open) {
  state.filtersOpen = open;
  syncFilterControls();
}

function rerunCurrentSearch() {
  writeUrl();
  if (state.channelId) runChannel(state.channelId, state.channelName);
  else if (state.imageSearch && state.imageFile) runImageSearch(state.imageFile);
  else if (state.similarId) runSimilar(state.similarId, state.similarTitle);
  else if (state.query) runSearch(state.query);
}

function toggleFilter(param, value) {
  const current = selectedFor(param);
  const next = current.includes(value)
    ? current.filter((item) => item !== value)
    : [...current, value];
  if (param === "curiosity_type") state.curiosityType = next;
  else state.scrollStopper = next;
  syncFilterControls();
  rerunCurrentSearch();
}

function setShortFilter(value) {
  state.isShort = value;
  syncFilterControls();
  rerunCurrentSearch();
}

function clearFilters() {
  if (!activeFilterCount()) return;
  state.curiosityType = [];
  state.scrollStopper = [];
  state.isShort = "";
  state.rangeFilters = {};
  renderFilterPanel();
  syncFilterControls();
  rerunCurrentSearch();
}

function renderTagRow(wrap, container, slugs, field, extraClass) {
  const values = Array.isArray(slugs) ? slugs.filter(Boolean) : [];
  container.innerHTML = "";
  if (!values.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const slug of values) {
    const chip = document.createElement("span");
    chip.className = `detail-tag ${extraClass || ""}`.trim();
    chip.textContent = tagLabel(slug, field);
    container.appendChild(chip);
  }
}

function channelLabel(result) {
  const name = result?.channel || "";
  const handle = result?.channel_handle || "";
  if (name && handle) return `${name} (${handle})`;
  return name || handle;
}

function updateMeta() {
  const count = state.results.length;
  channelNote.hidden = !state.channelId;
  if (state.channelId) {
    const name = state.channelName || "this channel";
    const handle = state.channelHandle ? ` (${state.channelHandle})` : "";
    resultMeta.textContent = `${name}${handle} · ${count} thumbnail${count === 1 ? "" : "s"}`;
    return;
  }
  if (state.similarId || state.imageSearch) {
    resultMeta.textContent = `${count} similar thumbnail${count === 1 ? "" : "s"}`;
    return;
  }
  resultMeta.textContent = `${count} match${count === 1 ? "" : "es"}`;
}

function updatePager() {
  const hasResults = state.results.length > 0;
  pager.hidden = !hasResults;
  pageStatus.hidden = !state.loadingMore;
  pageStatus.textContent = state.loadingMore ? "Loading more thumbnails…" : "";
  retryBtn.hidden = !state.pageError;
  const canLoadMore = Boolean(state.nextCursor) && !state.loadingMore && !state.pageError;
  loadMoreBtn.hidden = !canLoadMore;
  endNote.hidden = !(hasResults && !state.nextCursor && !state.loadingMore && !state.pageError);
}

function renderSkeletons(count = 8) {
  grid.innerHTML = "";
  for (let i = 0; i < count; i += 1) {
    const card = document.createElement("article");
    card.className = "card skeleton";
    card.innerHTML = `
      <div class="thumb-wrap"></div>
      <div class="card-body">
        <div class="sk-line"></div>
        <div class="sk-line short"></div>
      </div>
    `;
    grid.appendChild(card);
  }
}

function syncTechnicalDetails() {
  detailTechnical.hidden = !state.showTechnical;
  detailTechToggle.checked = state.showTechnical;
}

function logResultFeedback(action, result) {
  logFeedback({
    action,
    video_id: result.video_id,
    query: state.query || state.similarId || "",
    sort: state.sort,
    position: state.results.findIndex((item) => item.video_id === result.video_id),
  });
}

function openDetail(result) {
  logResultFeedback("details", result);
  detailImage.src = thumbnailUrl(result.video_id);
  detailImage.alt = result.title;
  detailTitle.textContent = result.title;
  detailChannel.textContent = channelLabel(result) || "";
  detailViews.textContent = formatViews(result.views);
  detailMatch.textContent = reasonLabels(result).join(" · ");
  const ocr = result.ocr_text || "No OCR text returned for this thumbnail.";
  detailOcr.innerHTML = result.ocr_text
    ? highlightTerms(ocr, highlightSource(result))
    : escapeHtml(ocr);

  if (result.caption) {
    detailCaptionWrap.hidden = false;
    detailCaption.textContent = result.caption;
  } else {
    detailCaptionWrap.hidden = true;
    detailCaption.textContent = "";
  }

  if (result.labels?.length) {
    detailLabelsWrap.hidden = false;
    detailLabels.textContent = result.labels.join(" · ");
  } else {
    detailLabelsWrap.hidden = true;
    detailLabels.textContent = "";
  }

  renderTagRow(detailCuriosityWrap, detailCuriosity, result.curiosity_types, "curiosity_types", "curiosity");
  renderTagRow(detailStoppersWrap, detailStoppers, result.scroll_stoppers, "scroll_stoppers", "stoppers");

  if (result.outlier_score != null) {
    detailOutlierWrap.hidden = false;
    detailOutlier.textContent = `${Number(result.outlier_score).toFixed(1)}x`;
  } else {
    detailOutlierWrap.hidden = true;
    detailOutlier.textContent = "";
  }

  if (result.rerank_score != null || result.rerank_reason) {
    detailRerankWrap.hidden = false;
    const score = result.rerank_score != null ? result.rerank_score.toFixed(2) : "";
    detailRerank.textContent = [score && `Score ${score}`, result.rerank_reason]
      .filter(Boolean)
      .join(" — ");
  } else {
    detailRerankWrap.hidden = true;
    detailRerank.textContent = "";
  }

  syncTechnicalDetails();
  dialog.showModal();
}

function hideThumbMenu() {
  thumbMenu.hidden = true;
  state.menuResult = null;
}

function openThumbMenu(result, anchor) {
  state.menuResult = result;
  thumbMenuWatch.href = watchUrl(result.video_id);
  thumbMenu.hidden = false;
  const rect = anchor.getBoundingClientRect();
  const top = Math.min(window.innerHeight - thumbMenu.offsetHeight - 8, rect.bottom + 6);
  const left = Math.min(window.innerWidth - thumbMenu.offsetWidth - 8, Math.max(8, rect.left));
  thumbMenu.style.top = `${Math.max(8, top)}px`;
  thumbMenu.style.left = `${left}px`;
}

function isSaved(videoId) {
  return groupsForVideo(videoId).length > 0;
}

function createCard(result, { savedGroupId = "" } = {}) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.videoId = result.video_id;

  const thumb = document.createElement("button");
  thumb.type = "button";
  thumb.className = "thumb-wrap";
  thumb.setAttribute("aria-haspopup", "menu");
  thumb.setAttribute("aria-label", `Open actions for ${result.title}`);

  const img = document.createElement("img");
  img.src = thumbnailUrl(result.video_id);
  img.alt = result.title;
  img.loading = "lazy";
  img.decoding = "async";
  img.width = 480;
  img.height = 360;
  thumb.appendChild(img);
  thumb.addEventListener("click", (event) => {
    event.stopPropagation();
    openThumbMenu(result, thumb);
  });

  if (result.similarity != null && (state.imageSearch || state.similarId)) {
    const badge = document.createElement("span");
    badge.className = "badge similarity-badge";
    badge.textContent = `${Math.round(result.similarity * 100)}% similar`;
    thumb.appendChild(badge);
  } else if (result.outlier_score != null) {
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = `${result.outlier_score.toFixed(1)}x`;
    thumb.appendChild(badge);
  }

  if (result.ocr_text) {
    const ocr = document.createElement("span");
    ocr.className = "ocr-hover";
    ocr.innerHTML = highlightTerms(result.ocr_text, highlightSource(result));
    thumb.appendChild(ocr);
  }

  const body = document.createElement("div");
  body.className = "card-body";

  const title = document.createElement("a");
  title.className = "card-title";
  title.href = watchUrl(result.video_id);
  title.target = "_blank";
  title.rel = "noopener noreferrer";
  title.textContent = result.title;
  title.addEventListener("click", () => logResultFeedback("watch", result));

  const meta = document.createElement("p");
  meta.className = "card-meta";
  meta.textContent = [channelLabel(result), formatViews(result.views)]
    .filter(Boolean)
    .join(" · ");

  const reasons = document.createElement("div");
  reasons.className = "reason-chips";
  for (const reason of result.match_reasons || []) {
    const chip = document.createElement("span");
    chip.className = `reason-chip ${reason}`;
    chip.textContent = REASON_LABELS[reason] || reason;
    reasons.appendChild(chip);
  }

  const actions = document.createElement("div");
  actions.className = "card-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "card-save";
  saveBtn.textContent = isSaved(result.video_id) ? "Saved" : "Save";
  saveBtn.setAttribute("aria-pressed", isSaved(result.video_id) ? "true" : "false");
  saveBtn.addEventListener("click", () => openSaveDialog(result));

  actions.append(saveBtn);
  if ((state.imageSearch || state.similarId) && !savedGroupId) {
    for (const [kind, label] of [["more", "More like this"], ["less", "Less like this"]]) {
      const refineBtn = document.createElement("button");
      refineBtn.type = "button";
      refineBtn.textContent = label;
      const active = (kind === "more" ? state.moreLike : state.lessLike).includes(result.video_id);
      refineBtn.setAttribute("aria-pressed", active ? "true" : "false");
      refineBtn.addEventListener("click", () => refineSimilarity(kind, result));
      actions.append(refineBtn);
    }
  }
  if (savedGroupId) {
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => {
      removeThumbnailFromGroup(savedGroupId, result.video_id);
      openSavedGroup(savedGroupId);
    });
    actions.append(removeBtn);
  }

  body.append(title, meta);
  if (reasons.childNodes.length) body.append(reasons);
  body.append(actions);
  card.append(thumb, body);
  return card;
}

function refineSimilarity(kind, result) {
  const addTo = kind === "more" ? state.moreLike : state.lessLike;
  const removeFrom = kind === "more" ? state.lessLike : state.moreLike;
  const removeIndex = removeFrom.indexOf(result.video_id);
  if (removeIndex >= 0) removeFrom.splice(removeIndex, 1);
  if (!addTo.includes(result.video_id)) addTo.push(result.video_id);
  logResultFeedback(kind === "more" ? "more_like" : "less_like", result);
  rerunCurrentSearch();
}

function appendResults(results) {
  const fragment = document.createDocumentFragment();
  for (const result of results) {
    if (state.seen.has(result.video_id)) continue;
    state.seen.add(result.video_id);
    state.results.push(result);
    fragment.appendChild(createCard(result));
  }
  grid.appendChild(fragment);
}

function requestOptions(extra = {}) {
  return {
    limit: config.defaultLimit,
    sort: state.sort,
    rerank: state.rerank,
    curiosity_type: state.curiosityType,
    scroll_stopper: state.scrollStopper,
    is_short: state.isShort || undefined,
    ...state.rangeFilters,
    diversify: state.diversify,
    min_similarity: state.minSimilarity || undefined,
    more_like: state.moreLike,
    less_like: state.lessLike,
    signal: state.abort.signal,
    ...extra,
  };
}

async function fetchPage(extra = {}) {
  if (state.channelId) {
    return searchChannel(state.channelId, requestOptions(extra));
  }
  if (state.imageSearch && state.imageFile) {
    if (extra.cursor) {
      return searchByCursor(extra.cursor, {
        limit: config.defaultLimit,
        signal: state.abort.signal,
      });
    }
    return searchByImage(state.imageFile, requestOptions(extra));
  }
  if (state.similarId) {
    return searchSimilar(state.similarId, requestOptions(extra));
  }
  return searchThumbnails(state.query, requestOptions(extra));
}

async function fetchPageWithFallback(extra = {}) {
  try {
    return await fetchPage(extra);
  } catch (error) {
    if (error instanceof SearchExpiredError && state.results.length) {
      return fetchPage({ exclude: [...state.seen] });
    }
    throw error;
  }
}

function fileExtension(name) {
  const match = String(name || "").toLowerCase().match(/(\.[a-z0-9]+)$/);
  return match ? match[1] : "";
}

function setUploadError(message) {
  uploadError.hidden = !message;
  uploadError.textContent = message || "";
}

function clearImageSearch({ resetInput = true } = {}) {
  if (state.imageUrl) URL.revokeObjectURL(state.imageUrl);
  state.imageSearch = false;
  state.imageFile = null;
  state.imageUrl = "";
  state.imagePreview = "";
  uploadPreview.hidden = true;
  uploadPreviewImage.removeAttribute("src");
  uploadPreviewName.textContent = "";
  if (resetInput) imageInput.value = "";
}

function showImagePreview(file, url) {
  uploadPreview.hidden = false;
  uploadPreviewImage.src = url;
  uploadPreviewName.textContent = file.name || "Pasted image";
}

function namedImageFile(file) {
  if (file?.name && fileExtension(file.name)) return file;
  const type = String(file?.type || "").toLowerCase();
  const extension = type === "image/png" ? ".png" : type === "image/webp" ? ".webp" : ".jpg";
  return new File([file], `pasted-image${extension}`, { type: file.type });
}

async function readImageFile(file) {
  const type = String(file?.type || "").toLowerCase();
  const extension = fileExtension(file?.name);
  const allowedExtensions = ALLOWED_IMAGE_TYPES[type];
  if (!allowedExtensions || !allowedExtensions.includes(extension)) {
    throw new Error("Use a JPG, PNG, or WebP image.");
  }
  if (file.size > MAX_IMAGE_BYTES) {
    throw new Error("That image is larger than 8 MB.");
  }

  const url = URL.createObjectURL(file);
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    if (!image.naturalWidth || !image.naturalHeight) {
      throw new Error("unreadable");
    }
  } catch {
    URL.revokeObjectURL(url);
    throw new Error("That image could not be read.");
  }
  return url;
}

async function makePreview(source) {
  try {
    const image = new Image();
    image.src = source;
    await image.decode();
    const canvas = document.createElement("canvas");
    canvas.width = 160;
    canvas.height = 90;
    const ctx = canvas.getContext("2d");
    ctx.drawImage(image, 0, 0, 160, 90);
    return canvas.toDataURL("image/jpeg", 0.6);
  } catch {
    return "";
  }
}

async function prepareImageFile(file, url) {
  try {
    const image = new Image();
    image.src = url;
    await image.decode();
    const aspect = image.naturalWidth / image.naturalHeight;
    const needsCrop = aspect < 1.6 || aspect > 1.95;
    if (!needsCrop && image.naturalWidth <= 1280 && file.size <= 2 * 1024 * 1024) {
      return file;
    }
    let sourceWidth = image.naturalWidth;
    let sourceHeight = image.naturalHeight;
    let sourceX = 0;
    let sourceY = 0;
    if (needsCrop) {
      if (aspect > 16 / 9) {
        sourceWidth = Math.round(sourceHeight * (16 / 9));
        sourceX = Math.round((image.naturalWidth - sourceWidth) / 2);
      } else {
        sourceHeight = Math.round(sourceWidth / (16 / 9));
        sourceY = Math.round((image.naturalHeight - sourceHeight) / 2);
      }
    }
    const scale = Math.min(1, 1280 / sourceWidth);
    const canvas = document.createElement("canvas");
    canvas.width = Math.round(sourceWidth * scale);
    canvas.height = Math.round(sourceHeight * scale);
    const ctx = canvas.getContext("2d");
    ctx.fillStyle = "#ffffff";
    ctx.fillRect(0, 0, canvas.width, canvas.height);
    ctx.drawImage(
      image,
      sourceX,
      sourceY,
      sourceWidth,
      sourceHeight,
      0,
      0,
      canvas.width,
      canvas.height,
    );
    const blob = await new Promise((resolve) => canvas.toBlob(resolve, "image/jpeg", 0.92));
    if (!blob) return file;
    return new File([blob], "thumbnail.jpg", { type: "image/jpeg" });
  } catch {
    return file;
  }
}

async function handleImageFile(file) {
  if (!file) return;
  setUploadError("");
  const named = namedImageFile(file);
  try {
    const url = await readImageFile(named);
    file = await prepareImageFile(named, url);
    state.moreLike = [];
    state.lessLike = [];
    if (state.imageUrl) URL.revokeObjectURL(state.imageUrl);
    state.imageFile = file;
    state.imageUrl = url;
    state.imageSearch = true;
    state.imagePreview = await makePreview(url);
    showImagePreview(file, url);
    await runImageSearch(file);
  } catch (error) {
    setUploadError(error?.message || "That image could not be used.");
  }
}

function rememberRecent(entry) {
  saveRecentSearch(entry);
  renderRecentSearches();
}

async function runImageSearch(file) {
  closeSavedView();
  clearChannel();
  if (!["match", "blend", "outlier"].includes(state.sort)) state.sort = "match";
  syncSortOptions();
  state.imageSearch = true;
  state.imageFile = file;
  state.query = "";
  state.similarId = "";
  state.similarTitle = "";
  input.value = "";
  writeUrl();
  syncFilterControls();
  await startSearch();
  rememberRecent({
    type: "image",
    label: file.name || "Uploaded image",
    preview: state.imagePreview,
  });
}

async function runSearch(query) {
  const q = query.trim();
  closeSavedView();
  clearImageSearch();
  clearChannel();
  if (!["match", "blend", "outlier"].includes(state.sort)) state.sort = "match";
  syncSortOptions();
  setUploadError("");
  state.query = q;
  state.similarId = "";
  state.similarTitle = "";
  input.value = q;
  writeUrl();
  syncFilterControls();

  if (!q) {
    resetResults();
    toolbar.hidden = true;
    pager.hidden = true;
    setStatus("");
    syncFilterControls();
    return;
  }

  await startSearch();
  rememberRecent({ type: "text", query: q, label: q });
}

async function runSimilar(videoId, title = "") {
  closeSavedView();
  clearImageSearch();
  clearChannel();
  if (!["match", "blend", "outlier"].includes(state.sort)) state.sort = "match";
  syncSortOptions();
  setUploadError("");
  state.moreLike = [];
  state.lessLike = [];
  state.similarId = videoId;
  state.similarTitle = title;
  state.query = "";
  writeUrl();
  syncFilterControls();
  input.value = title ? `Similar to: ${title}` : `Similar to ${videoId}`;
  await startSearch();
  rememberRecent({
    type: "similar",
    videoId,
    title,
    label: title || videoId,
    preview: thumbnailUrl(videoId),
  });
}

function clearChannel() {
  state.channelId = "";
  state.channelName = "";
  state.channelHandle = "";
  channelNote.hidden = true;
}

async function runChannel(channelId, channelName = "", channelHandle = "") {
  if (!channelId) {
    setStatus("This thumbnail has no channel id, so the channel view cannot open.", "error");
    return;
  }
  closeSavedView();
  clearImageSearch();
  setUploadError("");
  state.channelId = channelId;
  state.channelName = channelName;
  state.channelHandle = channelHandle || "";
  state.query = "";
  state.similarId = "";
  state.similarTitle = "";
  if (!["newest", "views", "outlier"].includes(state.sort)) state.sort = "newest";
  syncSortOptions();
  input.value = channelName ? `Channel: ${channelName}` : `Channel ${channelId}`;
  writeUrl();
  syncFilterControls();
  await startSearch();
  rememberRecent({
    type: "channel",
    channelId,
    channelName: state.channelName || channelName,
    label: state.channelName || channelName || channelId,
  });
}

function resetResults() {
  state.results = [];
  state.seen = new Set();
  state.searchId = null;
  state.nextCursor = null;
  state.pageError = false;
  state.loadingMore = false;
  grid.innerHTML = "";
}

async function startSearch() {
  state.abort?.abort();
  state.abort = new AbortController();
  state.loading = true;
  resetResults();
  toolbar.hidden = true;
  pager.hidden = true;
  setStatus("");
  renderSkeletons();
  hideRecentPanel();
  hideThumbMenu();

  try {
    const payload = await fetchPage();
    grid.innerHTML = "";
    state.searchId = payload.search_id;
    state.nextCursor = payload.next_cursor;
    if (payload.channel) {
      state.channelName = payload.channel;
      if (state.channelId) input.value = `Channel: ${payload.channel}`;
    }
    if (payload.channel_handle) state.channelHandle = payload.channel_handle;
    appendResults(payload.results || []);

    if (!state.results.length) {
      toolbar.hidden = false;
      resultMeta.textContent = "";
      channelNote.hidden = !state.channelId;
      setStatus(
        activeFilterCount()
          ? "No matches for these filters. Clear filters or try a different description."
          : state.channelId
            ? "No indexed thumbnails for this channel."
            : "No matches. Try a different description or one of the examples.",
      );
      return;
    }

    toolbar.hidden = false;
    updateMeta();
    updatePager();
  } catch (error) {
    if (error?.name === "AbortError") return;
    grid.innerHTML = "";
    toolbar.hidden = true;
    resultMeta.textContent = "";
    setStatus(
      error?.message || "Something went wrong while searching. Try again.",
      "error",
    );
  } finally {
    state.loading = false;
  }
}

async function loadMore() {
  if (state.savedOpen || state.loading || state.loadingMore || state.pageError) return;
  if (!state.nextCursor || !state.results.length) return;

  state.loadingMore = true;
  state.pageError = false;
  updatePager();

  try {
    let guard = 0;
    while (state.nextCursor && guard < 4) {
      guard += 1;
      const payload = await fetchPageWithFallback({ cursor: state.nextCursor });
      state.searchId = payload.search_id || state.searchId;
      state.nextCursor = payload.next_cursor;
      const before = state.results.length;
      appendResults(payload.results || []);
      if (state.results.length > before || !state.nextCursor) break;
    }
    updateMeta();
  } catch (error) {
    if (error?.name === "AbortError") return;
    state.pageError = true;
    pageStatus.hidden = false;
    pageStatus.textContent = error?.message || "Could not load more results.";
  } finally {
    state.loadingMore = false;
    updatePager();
  }
}

function renderRecentSearches() {
  const rows = loadRecentSearches();
  recentList.innerHTML = "";
  recentClear.hidden = rows.length === 0;
  if (!rows.length) {
    recentList.innerHTML = "<li class='recent-label'>No recent searches yet.</li>";
    return;
  }
  for (const entry of rows) {
    const item = document.createElement("li");
    item.className = "recent-item";
    const run = document.createElement("button");
    run.type = "button";
    run.className = "recent-run";
    if (entry.preview) {
      const img = document.createElement("img");
      img.src = entry.preview;
      img.alt = "";
      run.appendChild(img);
    }
    const copy = document.createElement("span");
    const type = document.createElement("span");
    type.className = "recent-type";
    type.textContent =
      entry.type === "similar"
        ? "Similar"
        : entry.type === "image"
          ? "Image"
          : entry.type === "channel"
            ? "Channel"
            : "Search";
    const label = document.createElement("span");
    label.className = "recent-label";
    label.textContent = entry.label || entry.query || "Untitled search";
    copy.append(type, document.createElement("br"), label);
    run.appendChild(copy);
    run.addEventListener("click", () => rerunRecent(entry));
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Remove";
    remove.addEventListener("click", () => {
      removeRecentSearch(entry.id);
      renderRecentSearches();
    });
    item.append(run, remove);
    recentList.appendChild(item);
  }
}

function showRecentPanel() {
  if (input.value.trim()) return;
  renderRecentSearches();
  recentPanel.hidden = false;
}

function hideRecentPanel() {
  recentPanel.hidden = true;
}

function rerunRecent(entry) {
  hideRecentPanel();
  if (entry.type === "similar") runSimilar(entry.videoId, entry.title);
  else if (entry.type === "channel") runChannel(entry.channelId, entry.channelName);
  else if (entry.type === "image") {
    setUploadError("Upload the image again to repeat this search. The original file was not kept.");
    if (entry.preview) {
      uploadPreview.hidden = false;
      uploadPreviewImage.src = entry.preview;
      uploadPreviewName.textContent = entry.label || "Uploaded image";
    }
    imageInput.click();
  } else runSearch(entry.query || entry.label);
}

function closeSavedView() {
  state.savedOpen = false;
  state.openGroupId = "";
  savedShell.hidden = true;
  resultsShell.hidden = false;
}

function renderSavedGroups() {
  const saved = loadSaved();
  savedTitle.textContent = "Saved groups";
  savedBack.hidden = true;
  savedGrid.hidden = true;
  savedGroups.hidden = false;
  savedGroups.innerHTML = "";
  if (!saved.groups.length) {
    savedGroups.innerHTML = "<p class='saved-note'>No saved groups yet. Use Save on a thumbnail.</p>";
    return;
  }
  for (const group of saved.groups) {
    const card = document.createElement("article");
    card.className = "group-card";
    const cover = group.items[0];
    if (cover) {
      const img = document.createElement("img");
      img.src = thumbnailUrl(cover.video_id);
      img.alt = "";
      card.appendChild(img);
    } else {
      const empty = document.createElement("div");
      empty.className = "group-cover";
      card.appendChild(empty);
    }
    const body = document.createElement("div");
    body.className = "group-card-body";
    const heading = document.createElement("h3");
    heading.textContent = group.name;
    const count = document.createElement("p");
    count.textContent = `${group.items.length} thumbnail${group.items.length === 1 ? "" : "s"}`;
    const actions = document.createElement("div");
    actions.className = "group-actions";
    const open = document.createElement("button");
    open.type = "button";
    open.textContent = "Open";
    open.addEventListener("click", () => openSavedGroup(group.id));
    const rename = document.createElement("button");
    rename.type = "button";
    rename.textContent = "Rename";
    rename.addEventListener("click", () => {
      const name = window.prompt("Rename group", group.name);
      if (name == null) return;
      renameGroup(group.id, name);
      renderSavedGroups();
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.textContent = "Delete";
    remove.addEventListener("click", () => {
      deleteGroup(group.id);
      renderSavedGroups();
    });
    actions.append(open, rename, remove);
    body.append(heading, count, actions);
    card.appendChild(body);
    savedGroups.appendChild(card);
  }
}

function openSavedGroup(groupId) {
  const group = loadSaved().groups.find((item) => item.id === groupId);
  if (!group) {
    renderSavedGroups();
    return;
  }
  state.openGroupId = groupId;
  savedTitle.textContent = group.name;
  savedBack.hidden = false;
  savedGroups.hidden = true;
  savedGrid.hidden = false;
  savedGrid.innerHTML = "";
  if (!group.items.length) {
    savedGrid.innerHTML = "<p class='saved-note'>This group is empty.</p>";
    return;
  }
  for (const item of group.items) {
    savedGrid.appendChild(createCard(item, { savedGroupId: groupId }));
  }
}

function openSavedView() {
  state.savedOpen = true;
  savedShell.hidden = false;
  resultsShell.hidden = true;
  hideThumbMenu();
  writeUrl();
  if (state.openGroupId) openSavedGroup(state.openGroupId);
  else renderSavedGroups();
}

function openSaveDialog(result) {
  state.pendingSave = result;
  saveTitle.textContent = result.title;
  saveNewGroup.value = "";
  const saved = loadSaved();
  saveGroups.innerHTML = "";
  if (!saved.groups.length) {
    saveGroups.innerHTML = "<p class='saved-note'>Create a group to save this thumbnail.</p>";
  }
  for (const group of saved.groups) {
    const label = document.createElement("label");
    label.className = "save-group-option";
    const box = document.createElement("input");
    box.type = "checkbox";
    box.value = group.id;
    box.checked = group.items.some((item) => item.video_id === result.video_id);
    label.append(box, document.createTextNode(group.name));
    saveGroups.appendChild(label);
  }
  saveDialog.showModal();
}

function refreshSaveButtons() {
  for (const card of document.querySelectorAll(".card[data-video-id]")) {
    const button = card.querySelector(".card-save");
    if (!button) continue;
    const saved = isSaved(card.dataset.videoId);
    button.textContent = saved ? "Saved" : "Save";
    button.setAttribute("aria-pressed", saved ? "true" : "false");
  }
}

form.addEventListener("submit", (event) => {
  event.preventDefault();
  runSearch(input.value);
});

chips.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-query]");
  if (!button) return;
  runSearch(button.dataset.query);
});

sortSelect.addEventListener("change", () => {
  state.sort = sortSelect.value;
  rerunCurrentSearch();
});

diversifyToggle.addEventListener("change", () => {
  state.diversify = diversifyToggle.checked;
  rerunCurrentSearch();
});

similarityRange.addEventListener("change", () => {
  state.minSimilarity = Number(similarityRange.value) / 100;
  syncSortOptions();
  rerunCurrentSearch();
});

rerankToggle.addEventListener("change", () => {
  state.rerank = rerankToggle.checked;
  rerankNote.hidden = !state.rerank;
  rerunCurrentSearch();
});

imageInput.addEventListener("change", () => {
  handleImageFile(imageInput.files?.[0]);
});

uploadClear.addEventListener("click", () => {
  clearImageSearch();
  setUploadError("");
  resetResults();
  toolbar.hidden = true;
  pager.hidden = true;
  setStatus("");
  syncFilterControls();
  input.focus();
});

function setDropActive(active) {
  document.body.classList.toggle("drop-target", active);
  dropOverlay.hidden = !active;
}

window.addEventListener("dragenter", (event) => {
  if (![...event.dataTransfer.types].includes("Files")) return;
  event.preventDefault();
  setDropActive(true);
});

window.addEventListener("dragover", (event) => {
  if (![...event.dataTransfer.types].includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = "copy";
  setDropActive(true);
});

window.addEventListener("dragleave", (event) => {
  if (event.relatedTarget) return;
  setDropActive(false);
});

window.addEventListener("drop", (event) => {
  if (![...event.dataTransfer.types].includes("Files")) return;
  event.preventDefault();
  setDropActive(false);
  handleImageFile(event.dataTransfer.files?.[0]);
});

window.addEventListener("paste", (event) => {
  const items = [...(event.clipboardData?.items || [])];
  const imageItem = items.find((item) => item.kind === "file" && item.type.startsWith("image/"));
  const file = imageItem?.getAsFile() || [...(event.clipboardData?.files || [])][0];
  if (!file) return;
  event.preventDefault();
  handleImageFile(file);
});

filtersToggle.addEventListener("click", () => {
  setFiltersOpen(!state.filtersOpen);
});

filtersPanel.addEventListener("click", (event) => {
  const shortChip = event.target.closest(".filter-chip[data-short]");
  if (shortChip) {
    setShortFilter(shortChip.dataset.short);
    return;
  }
  const chip = event.target.closest(".filter-chip");
  if (!chip) return;
  toggleFilter(chip.dataset.param, chip.dataset.value);
});

clearFiltersBtn.addEventListener("click", () => clearFilters());

filtersPanel.addEventListener("change", (event) => {
  const field = event.target.closest("[data-range-filter]");
  if (!field) return;
  const key = field.dataset.rangeFilter;
  const value = field.value.trim();
  if (value) state.rangeFilters[key] = value;
  else delete state.rangeFilters[key];
  syncFilterControls();
  rerunCurrentSearch();
});

feedbackExport?.addEventListener("click", () => {
  const payload = JSON.stringify({ exportedAt: new Date().toISOString(), feedback: loadFeedbackLog() }, null, 2);
  const url = URL.createObjectURL(new Blob([payload], { type: "application/json" }));
  const link = document.createElement("a");
  link.href = url;
  link.download = "thumbnail-search-feedback.json";
  link.click();
  URL.revokeObjectURL(url);
});

loadMoreBtn.addEventListener("click", () => loadMore());
retryBtn.addEventListener("click", () => {
  state.pageError = false;
  loadMore();
});

input.addEventListener("focus", () => showRecentPanel());
input.addEventListener("click", () => showRecentPanel());
input.addEventListener("input", () => {
  if (input.value.trim()) hideRecentPanel();
  else showRecentPanel();
});
recentClear.addEventListener("click", () => {
  clearRecentSearches();
  renderRecentSearches();
});

thumbMenu.addEventListener("click", (event) => {
  const button = event.target.closest("button[data-action]");
  if (!button || !state.menuResult) return;
  const result = state.menuResult;
  hideThumbMenu();
  logResultFeedback(button.dataset.action, result);
  if (button.dataset.action === "similar") runSimilar(result.video_id, result.title);
  if (button.dataset.action === "channel") {
    runChannel(result.channel_id, result.channel, result.channel_handle);
  }
  if (button.dataset.action === "details") openDetail(result);
});

document.addEventListener("click", (event) => {
  if (!thumbMenu.hidden && !thumbMenu.contains(event.target)) hideThumbMenu();
  if (!recentPanel.hidden && !recentPanel.contains(event.target) && event.target !== input) {
    hideRecentPanel();
  }
});

savedToggle.addEventListener("click", () => {
  state.openGroupId = "";
  openSavedView();
});
savedBack.addEventListener("click", () => {
  state.openGroupId = "";
  renderSavedGroups();
});

saveForm.addEventListener("submit", (event) => {
  const submitter = event.submitter;
  if (!submitter || submitter.value !== "save" || !state.pendingSave) return;
  event.preventDefault();
  const newName = saveNewGroup.value.trim();
  if (newName) createGroup(newName);
  const boxes = [...saveGroups.querySelectorAll("input[type=checkbox]")];
  if (newName) {
    const created = loadSaved().groups[0];
    if (created) saveThumbnailToGroup(created.id, state.pendingSave);
  }
  for (const box of boxes) {
    if (box.checked) saveThumbnailToGroup(box.value, state.pendingSave);
    else removeThumbnailFromGroup(box.value, state.pendingSave.video_id);
  }
  logResultFeedback("save", state.pendingSave);
  saveDialog.close();
  refreshSaveButtons();
  if (state.savedOpen && !state.openGroupId) renderSavedGroups();
});

detailTechToggle.addEventListener("change", () => {
  state.showTechnical = detailTechToggle.checked;
  saveShowTechnicalDetails(state.showTechnical);
  syncTechnicalDetails();
});

const params = new URLSearchParams(window.location.search);
const initialSort = params.get("sort");
if (initialSort) state.sort = initialSort;
if (params.get("rerank") === "1" || params.get("rerank") === "true") {
  state.rerank = true;
  rerankToggle.checked = true;
  rerankNote.hidden = false;
}
state.curiosityType = parseSlugList(
  params.get("curiosity_type"),
  knownValues(FILTER_GROUPS[0].options),
);
state.scrollStopper = parseSlugList(
  params.get("scroll_stopper"),
  knownValues(FILTER_GROUPS[1].options),
);
if (params.get("is_short") === "true" || params.get("is_short") === "false") {
  state.isShort = params.get("is_short");
}
for (const [key] of RANGE_FILTERS) {
  const value = params.get(key);
  if (value) state.rangeFilters[key] = value;
}
if (activeFilterCount()) state.filtersOpen = true;
syncSortOptions();
renderFilterPanel();

const similar = params.get("similar");
const query = params.get("q");
const channel = params.get("channel");
if (params.get("saved") === "1") openSavedView();
else if (channel) runChannel(channel);
else if (similar) runSimilar(similar);
else if (query) runSearch(query);
else input.focus();
