import { config, isMockMode } from "./config.js";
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
  loadRecentSearches,
  loadSaved,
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
const modePill = document.getElementById("mode-pill");
const pager = document.getElementById("pager");
const pageStatus = document.getElementById("page-status");
const loadMoreBtn = document.getElementById("load-more");
const retryBtn = document.getElementById("retry-page");
const endNote = document.getElementById("end-note");
const sentinel = document.getElementById("scroll-sentinel");
const detailShell = document.getElementById("detail-shell");
const detailBack = document.getElementById("detail-back");
const detailImage = document.getElementById("detail-image");
const detailTitle = document.getElementById("detail-title");
const detailChannel = document.getElementById("detail-channel");
const detailViews = document.getElementById("detail-views");
const detailType = document.getElementById("detail-type");
const detailDate = document.getElementById("detail-date");
const detailOutlierCard = document.getElementById("detail-outlier-card");
const detailOutlierMetric = document.getElementById("detail-outlier-metric");
const detailViewsCard = document.getElementById("detail-views-card");
const detailViewsMetric = document.getElementById("detail-views-metric");
const detailSave = document.getElementById("detail-save");
const detailShare = document.getElementById("detail-share");
const detailAssets = document.getElementById("detail-assets");
const detailYoutube = document.getElementById("detail-youtube");
const detailSimilarGrid = document.getElementById("detail-similar-grid");
const resultCount = document.getElementById("result-count");
const typePills = document.getElementById("type-pills");
const navBrowse = document.getElementById("nav-browse");
const collectionFilter = document.getElementById("collection-filter");
const createCollectionBtn = document.getElementById("create-collection");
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
  ["outlier", "Outlier score"],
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
  sort: "match",
  rerank: false,
  filtersOpen: false,
  curiosityType: [],
  scrollStopper: [],
  isShort: "",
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
  detailOpen: false,
  detailResult: null,
  collectionQuery: "",
  showTechnical: loadShowTechnicalDetails(),
};

modePill.textContent = isMockMode() ? "Mock results" : "Live API";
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
  history.replaceState(null, "", url);
}

function writeFilterParam(url, key, values) {
  if (values.length) url.searchParams.set(key, values.join(","));
  else url.searchParams.delete(key);
}

function activeFilterCount() {
  return state.curiosityType.length + state.scrollStopper.length + (state.isShort ? 1 : 0);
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
  rerankLabel.hidden = Boolean(state.channelId);
  rerankNote.hidden = Boolean(state.channelId) || !state.rerank;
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
  syncFilterControls();
}

function syncLandingChrome() {
  chips.hidden = searchActive();
}

function syncFilterControls() {
  syncLandingChrome();
  const count = activeFilterCount();
  filterCount.hidden = count === 0;
  filterCount.textContent = String(count);
  clearFiltersBtn.hidden = count === 0;
  filtersToggle.setAttribute("aria-expanded", state.filtersOpen ? "true" : "false");
  filtersPanel.hidden = !state.filtersOpen || !searchActive();
  for (const pill of typePills.querySelectorAll(".type-pill")) {
    pill.classList.toggle("is-active", pill.dataset.short === state.isShort);
  }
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

function updateMeta() {
  const count = state.results.length;
  channelNote.hidden = !state.channelId;
  if (state.channelId) {
    const name = state.channelName || "this channel";
    resultMeta.textContent = `${name} · ${count} thumbnail${count === 1 ? "" : "s"}`;
  } else if (state.similarId || state.imageSearch) {
    resultMeta.textContent = `${count} similar thumbnail${count === 1 ? "" : "s"}`;
  } else {
    resultMeta.textContent = `${count} match${count === 1 ? "" : "es"}`;
  }
  if (resultCount) {
    resultCount.textContent = count
      ? `Showing 1 - ${count} of ${count}${state.nextCursor ? "+" : ""} results`
      : "";
  }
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

function formatUploadDate(value) {
  const text = String(value || "").replace(/-/g, "");
  if (!/^\d{8}$/.test(text)) return "";
  const date = new Date(`${text.slice(0, 4)}-${text.slice(4, 6)}-${text.slice(6, 8)}T00:00:00Z`);
  if (Number.isNaN(date.getTime())) return "";
  return date.toLocaleDateString("en-US", { month: "short", day: "numeric", year: "numeric", timeZone: "UTC" });
}

function closeDetail() {
  state.detailOpen = false;
  state.detailResult = null;
  detailShell.hidden = true;
  if (state.savedOpen) savedShell.hidden = false;
  else resultsShell.hidden = false;
}

async function loadDetailSimilar(result) {
  detailSimilarGrid.innerHTML = "";
  try {
    const payload = await searchSimilar(result.video_id, { limit: 4, sort: "match" });
    for (const item of payload.results || []) {
      if (item.video_id === result.video_id) continue;
      detailSimilarGrid.appendChild(createCard(item));
    }
  } catch {
    detailSimilarGrid.innerHTML = "";
  }
}

function openDetail(result) {
  state.detailOpen = true;
  state.detailResult = result;
  resultsShell.hidden = true;
  savedShell.hidden = true;
  detailShell.hidden = false;
  hideThumbMenu();
  window.scrollTo(0, 0);
  detailImage.src = thumbnailUrl(result.video_id);
  detailImage.alt = result.title;
  detailTitle.textContent = result.title;
  detailChannel.textContent = result.channel || "";
  detailViews.textContent = formatViews(result.views);
  detailYoutube.href = watchUrl(result.video_id);
  detailAssets.href = thumbnailUrl(result.video_id);
  detailAssets.setAttribute("download", `${result.video_id}.jpg`);
  if (result.is_short === true || result.is_short === false) {
    detailType.hidden = false;
    detailType.textContent = result.is_short ? "Shorts" : "Long-form";
  } else {
    detailType.hidden = true;
    detailType.textContent = "";
  }
  const pulled = formatUploadDate(result.upload_date);
  detailDate.hidden = !pulled;
  detailDate.textContent = pulled;
  if (result.outlier_score != null) {
    detailOutlierCard.hidden = false;
    detailOutlierMetric.textContent = `${Number(result.outlier_score).toFixed(1)}x`;
  } else {
    detailOutlierCard.hidden = true;
    detailOutlierMetric.textContent = "";
  }
  if (result.views != null) {
    detailViewsCard.hidden = false;
    detailViewsMetric.textContent = formatViews(result.views).replace(/ views$/, "");
  } else {
    detailViewsCard.hidden = true;
    detailViewsMetric.textContent = "";
  }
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
  loadDetailSimilar(result);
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

  const media = document.createElement("div");
  media.className = "card-media";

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
  thumb.addEventListener("contextmenu", (event) => {
    event.preventDefault();
    openThumbMenu(result, thumb);
  });

  if (result.outlier_score != null) {
    const badge = document.createElement("span");
    badge.className = "badge";
    badge.textContent = `${result.outlier_score.toFixed(1)}x`;
    media.appendChild(badge);
  }

  if (result.ocr_text) {
    const ocr = document.createElement("span");
    ocr.className = "ocr-hover";
    ocr.innerHTML = highlightTerms(result.ocr_text, highlightSource(result));
    media.appendChild(ocr);
  }

  const overlay = document.createElement("div");
  overlay.className = "card-overlay";
  const overlayRow = document.createElement("div");
  overlayRow.className = "overlay-row";
  const overlayActions = document.createElement("div");
  overlayActions.className = "overlay-actions";

  const saveBtn = document.createElement("button");
  saveBtn.type = "button";
  saveBtn.className = "card-save";
  saveBtn.setAttribute("aria-label", isSaved(result.video_id) ? "Saved" : "Save to collection");
  saveBtn.setAttribute("aria-pressed", isSaved(result.video_id) ? "true" : "false");
  saveBtn.innerHTML = '<iconify-icon icon="lucide:bookmark"></iconify-icon>';
  saveBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    openSaveDialog(result);
  });

  const detailsBtn = document.createElement("button");
  detailsBtn.type = "button";
  detailsBtn.className = "details-btn";
  detailsBtn.textContent = "Details";
  detailsBtn.addEventListener("click", (event) => {
    event.stopPropagation();
    openDetail(result);
  });

  overlayActions.append(saveBtn);
  overlayRow.append(overlayActions, detailsBtn);
  overlay.append(overlayRow);
  media.append(thumb, overlay);

  const body = document.createElement("div");
  body.className = "card-body";

  const title = document.createElement("a");
  title.className = "card-title";
  title.href = watchUrl(result.video_id);
  title.target = "_blank";
  title.rel = "noopener noreferrer";
  title.textContent = result.title;

  const meta = document.createElement("p");
  meta.className = "card-meta";
  meta.textContent = result.channel || "";

  const stats = document.createElement("div");
  stats.className = "card-stats";
  const views = formatViews(result.views);
  if (views) {
    const viewsEl = document.createElement("span");
    viewsEl.textContent = views;
    stats.appendChild(viewsEl);
  }
  const uploaded = formatUploadDate(result.upload_date);
  if (uploaded) {
    if (stats.childNodes.length) {
      const dot = document.createElement("span");
      dot.className = "dot";
      stats.appendChild(dot);
    }
    const dateEl = document.createElement("span");
    dateEl.textContent = uploaded;
    stats.appendChild(dateEl);
  }

  const reasons = document.createElement("div");
  reasons.className = "reason-chips";
  for (const reason of result.match_reasons || []) {
    const chip = document.createElement("span");
    chip.className = `reason-chip ${reason}`;
    chip.textContent = REASON_LABELS[reason] || reason;
    reasons.appendChild(chip);
  }

  body.append(title, meta);
  if (stats.childNodes.length) body.append(stats);
  if (reasons.childNodes.length) body.append(reasons);
  if (savedGroupId) {
    const removeBtn = document.createElement("button");
    removeBtn.type = "button";
    removeBtn.className = "card-remove";
    removeBtn.textContent = "Remove";
    removeBtn.addEventListener("click", () => {
      removeThumbnailFromGroup(savedGroupId, result.video_id);
      openSavedGroup(savedGroupId);
    });
    body.append(removeBtn);
  }
  card.append(media, body);
  return card;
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

async function handleImageFile(file) {
  if (!file) return;
  setUploadError("");
  const named = namedImageFile(file);
  try {
    const url = await readImageFile(named);
    file = named;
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
  closeDetail();
  closeSavedView();
  clearChannel();
  if (!["match", "outlier"].includes(state.sort)) state.sort = "match";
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
  closeDetail();
  closeSavedView();
  clearImageSearch();
  clearChannel();
  if (!["match", "outlier"].includes(state.sort)) state.sort = "match";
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
  closeDetail();
  closeSavedView();
  clearImageSearch();
  clearChannel();
  if (!["match", "outlier"].includes(state.sort)) state.sort = "match";
  syncSortOptions();
  setUploadError("");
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
  channelNote.hidden = true;
}

async function runChannel(channelId, channelName = "") {
  if (!channelId) {
    setStatus("This thumbnail has no channel id, so the channel view cannot open.", "error");
    return;
  }
  closeDetail();
  closeSavedView();
  clearImageSearch();
  setUploadError("");
  state.channelId = channelId;
  state.channelName = channelName;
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
  closeDetail();
  resultsShell.hidden = false;
}

function formatUpdated(updatedAt) {
  if (!updatedAt) return "";
  const delta = Date.now() - updatedAt;
  const minutes = Math.round(delta / 60000);
  if (minutes < 1) return "Updated just now";
  if (minutes < 60) return `Updated ${minutes}m ago`;
  const hours = Math.round(minutes / 60);
  if (hours < 24) return `Updated ${hours}h ago`;
  const days = Math.round(hours / 24);
  if (days === 1) return "Updated Yesterday";
  if (days < 14) return `Updated ${days} days ago`;
  return `Updated ${new Date(updatedAt).toLocaleDateString("en-US", { month: "short", day: "numeric" })}`;
}

function createCollection() {
  const name = window.prompt("Collection name", "");
  if (name == null) return;
  createGroup(name);
  state.openGroupId = "";
  renderSavedGroups();
}

function renderSavedGroups() {
  const saved = loadSaved();
  const query = state.collectionQuery.trim().toLowerCase();
  const groups = saved.groups
    .filter((group) => !query || group.name.toLowerCase().includes(query))
    .sort((a, b) => (b.updatedAt || 0) - (a.updatedAt || 0));
  savedTitle.textContent = "Saved Collections";
  savedBack.hidden = true;
  savedGrid.hidden = true;
  savedGroups.hidden = false;
  savedGroups.innerHTML = "";
  if (!saved.groups.length) {
    savedGroups.innerHTML = `
      <div class="saved-empty">
        <h2 class="clash">No collections found</h2>
        <p class="saved-note">You haven't created any collections yet. Start by bookmarking thumbnails or create your first collection manually.</p>
      </div>
    `;
  }
  for (const group of groups) {
    const card = document.createElement("article");
    card.className = "collection-card";
    const preview = document.createElement("div");
    preview.className = "collection-preview";
    const gridPreview = document.createElement("div");
    gridPreview.className = "preview-grid";
    for (let i = 0; i < 4; i += 1) {
      const item = group.items[i];
      if (i === 3 && group.items.length > 4) {
        const more = document.createElement("div");
        more.className = "preview-more";
        more.textContent = `+${group.items.length - 3}`;
        gridPreview.appendChild(more);
      } else if (item) {
        const img = document.createElement("img");
        img.src = thumbnailUrl(item.video_id);
        img.alt = "";
        gridPreview.appendChild(img);
      } else {
        const empty = document.createElement("div");
        empty.className = "preview-empty";
        empty.innerHTML = '<iconify-icon icon="lucide:image"></iconify-icon>';
        gridPreview.appendChild(empty);
      }
    }
    const overlay = document.createElement("div");
    overlay.className = "action-overlay";
    const open = document.createElement("button");
    open.type = "button";
    open.className = "open-collection";
    open.setAttribute("aria-label", `Open ${group.name}`);
    open.innerHTML = '<iconify-icon icon="lucide:external-link"></iconify-icon>';
    open.addEventListener("click", (event) => {
      event.stopPropagation();
      openSavedGroup(group.id);
    });
    const rename = document.createElement("button");
    rename.type = "button";
    rename.setAttribute("aria-label", `Rename ${group.name}`);
    rename.innerHTML = '<iconify-icon icon="lucide:pencil"></iconify-icon>';
    rename.addEventListener("click", (event) => {
      event.stopPropagation();
      const name = window.prompt("Rename collection", group.name);
      if (name == null) return;
      renameGroup(group.id, name);
      renderSavedGroups();
    });
    const remove = document.createElement("button");
    remove.type = "button";
    remove.className = "delete-collection";
    remove.setAttribute("aria-label", `Delete ${group.name}`);
    remove.innerHTML = '<iconify-icon icon="lucide:trash-2"></iconify-icon>';
    remove.addEventListener("click", (event) => {
      event.stopPropagation();
      deleteGroup(group.id);
      renderSavedGroups();
    });
    overlay.append(open, rename, remove);
    preview.append(gridPreview, overlay);
    const heading = document.createElement("h3");
    heading.className = "clash";
    heading.textContent = group.name;
    const meta = document.createElement("div");
    meta.className = "collection-meta";
    const count = document.createElement("span");
    count.textContent = `${group.items.length} item${group.items.length === 1 ? "" : "s"}`;
    meta.appendChild(count);
    const updated = formatUpdated(group.updatedAt);
    if (updated) {
      const stamp = document.createElement("span");
      stamp.textContent = updated;
      meta.appendChild(stamp);
    }
    card.append(preview, heading, meta);
    card.addEventListener("click", () => openSavedGroup(group.id));
    savedGroups.appendChild(card);
  }
  const createCardEl = document.createElement("button");
  createCardEl.type = "button";
  createCardEl.className = "create-collection-card";
  createCardEl.innerHTML = `
    <span class="create-plus"><iconify-icon icon="lucide:plus"></iconify-icon></span>
    <h3>Create New Collection</h3>
    <p>Group your inspirations for specific projects or niches.</p>
  `;
  createCardEl.addEventListener("click", createCollection);
  savedGroups.appendChild(createCardEl);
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
  state.detailOpen = false;
  detailShell.hidden = true;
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
  if (button.dataset.action === "similar") runSimilar(result.video_id, result.title);
  if (button.dataset.action === "channel") runChannel(result.channel_id, result.channel);
  if (button.dataset.action === "details") openDetail(result);
  if (button.dataset.action === "save") openSaveDialog(result);
});

typePills.addEventListener("click", (event) => {
  const pill = event.target.closest(".type-pill");
  if (!pill) return;
  setShortFilter(pill.dataset.short);
});

navBrowse.addEventListener("click", () => {
  closeDetail();
  closeSavedView();
  input.focus();
});
document.getElementById("mobile-browse").addEventListener("click", () => {
  closeDetail();
  closeSavedView();
});
document.getElementById("mobile-search").addEventListener("click", () => {
  closeDetail();
  closeSavedView();
  input.focus();
});
document.getElementById("mobile-collections").addEventListener("click", () => {
  state.openGroupId = "";
  openSavedView();
});

detailBack.addEventListener("click", () => closeDetail());
detailSave.addEventListener("click", () => {
  if (state.detailResult) openSaveDialog(state.detailResult);
});
detailShare.addEventListener("click", async () => {
  if (!state.detailResult) return;
  const url = watchUrl(state.detailResult.video_id);
  try {
    if (navigator.share) await navigator.share({ title: state.detailResult.title, url });
    else await navigator.clipboard.writeText(url);
  } catch {
    // Share cancelled or clipboard unavailable.
  }
});
detailChannel.addEventListener("click", () => {
  if (!state.detailResult) return;
  const result = state.detailResult;
  closeDetail();
  runChannel(result.channel_id, result.channel);
});

collectionFilter.addEventListener("input", () => {
  state.collectionQuery = collectionFilter.value;
  if (state.savedOpen && !state.openGroupId) renderSavedGroups();
});
createCollectionBtn.addEventListener("click", () => {
  if (!state.savedOpen) openSavedView();
  createCollection();
});

window.addEventListener("keydown", (event) => {
  if ((event.metaKey || event.ctrlKey) && event.key.toLowerCase() === "k") {
    event.preventDefault();
    input.focus();
  }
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
