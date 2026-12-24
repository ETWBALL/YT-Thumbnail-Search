import { config, isMockMode } from "./config.js";
import {
  SearchExpiredError,
  searchByCursor,
  searchByImage,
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

const form = document.getElementById("search-form");
const input = document.getElementById("search-input");
const chips = document.getElementById("example-chips");
const grid = document.getElementById("results-grid");
const statusEl = document.getElementById("status");
const toolbar = document.getElementById("toolbar");
const resultMeta = document.getElementById("result-meta");
const sortSelect = document.getElementById("sort-select");
const rerankToggle = document.getElementById("rerank-toggle");
const rerankNote = document.getElementById("rerank-note");
const modePill = document.getElementById("mode-pill");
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
const detailOcr = document.getElementById("detail-ocr");
const detailMatch = document.getElementById("detail-match");
const detailCaption = document.getElementById("detail-caption");
const detailLabels = document.getElementById("detail-labels");
const detailRerank = document.getElementById("detail-rerank");
const detailCaptionWrap = document.getElementById("detail-caption-wrap");
const detailLabelsWrap = document.getElementById("detail-labels-wrap");
const detailRerankWrap = document.getElementById("detail-rerank-wrap");
const detailCuriosityWrap = document.getElementById("detail-curiosity-wrap");
const detailStoppersWrap = document.getElementById("detail-stoppers-wrap");
const detailCuriosity = document.getElementById("detail-curiosity");
const detailStoppers = document.getElementById("detail-stoppers");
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

const state = {
  query: "",
  similarId: "",
  similarTitle: "",
  imageSearch: false,
  imageFile: null,
  imageUrl: "",
  sort: "match",
  rerank: false,
  filtersOpen: false,
  curiosityType: [],
  scrollStopper: [],
  results: [],
  seen: new Set(),
  searchId: null,
  nextCursor: null,
  loading: false,
  loadingMore: false,
  pageError: false,
  abort: null,
};

modePill.textContent = isMockMode() ? "Mock results" : "Live API";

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

function writeUrl() {
  const url = new URL(window.location.href);
  url.searchParams.delete("q");
  url.searchParams.delete("similar");
  if (state.similarId) url.searchParams.set("similar", state.similarId);
  else if (state.query) url.searchParams.set("q", state.query);
  if (state.sort !== "match") url.searchParams.set("sort", state.sort);
  else url.searchParams.delete("sort");
  if (state.rerank) url.searchParams.set("rerank", "1");
  else url.searchParams.delete("rerank");
  writeFilterParam(url, "curiosity_type", state.curiosityType);
  writeFilterParam(url, "scroll_stopper", state.scrollStopper);
  history.replaceState(null, "", url);
}

function writeFilterParam(url, key, values) {
  if (values.length) url.searchParams.set(key, values.join(","));
  else url.searchParams.delete(key);
}

function activeFilterCount() {
  return state.curiosityType.length + state.scrollStopper.length;
}

function selectedFor(param) {
  return param === "curiosity_type" ? state.curiosityType : state.scrollStopper;
}

function renderFilterPanel() {
  filtersPanel.innerHTML = "";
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

function syncFilterControls() {
  const count = activeFilterCount();
  filterCount.hidden = count === 0;
  filterCount.textContent = String(count);
  clearFiltersBtn.hidden = count === 0;
  filtersToggle.setAttribute("aria-expanded", state.filtersOpen ? "true" : "false");
  const searchActive = Boolean(state.query || state.similarId || state.imageSearch);
  filtersPanel.hidden = !state.filtersOpen || !searchActive;
  for (const chip of filtersPanel.querySelectorAll(".filter-chip")) {
    const selected = selectedFor(chip.dataset.param);
    chip.setAttribute("aria-pressed", selected.includes(chip.dataset.value) ? "true" : "false");
  }
}

function setFiltersOpen(open) {
  state.filtersOpen = open;
  syncFilterControls();
}

function rerunCurrentSearch() {
  writeUrl();
  if (state.imageSearch && state.imageFile) runImageSearch(state.imageFile);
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

function clearFilters() {
  if (!activeFilterCount()) return;
  state.curiosityType = [];
  state.scrollStopper = [];
  syncFilterControls();
  rerunCurrentSearch();
}

function renderTagRow(wrap, container, slugs, field) {
  const values = Array.isArray(slugs) ? slugs.filter(Boolean) : [];
  container.innerHTML = "";
  if (!values.length) {
    wrap.hidden = true;
    return;
  }
  wrap.hidden = false;
  for (const slug of values) {
    const chip = document.createElement("span");
    chip.className = "detail-tag";
    chip.textContent = tagLabel(slug, field);
    container.appendChild(chip);
  }
}

function updateMeta() {
  const count = state.results.length;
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

function openDetail(result) {
  detailImage.src = thumbnailUrl(result.video_id);
  detailImage.alt = result.title;
  detailTitle.textContent = result.title;
  detailChannel.textContent = [result.channel, formatViews(result.views)]
    .filter(Boolean)
    .join(" · ");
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

  renderTagRow(detailCuriosityWrap, detailCuriosity, result.curiosity_types, "curiosity_types");
  renderTagRow(detailStoppersWrap, detailStoppers, result.scroll_stoppers, "scroll_stoppers");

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

  dialog.showModal();
}

function createCard(result) {
  const card = document.createElement("article");
  card.className = "card";
  card.dataset.videoId = result.video_id;

  const href = watchUrl(result.video_id);
  const thumb = document.createElement("a");
  thumb.className = "thumb-wrap";
  thumb.href = href;
  thumb.target = "_blank";
  thumb.rel = "noopener noreferrer";

  const img = document.createElement("img");
  img.src = thumbnailUrl(result.video_id);
  img.alt = result.title;
  img.loading = "lazy";
  img.decoding = "async";
  img.width = 480;
  img.height = 360;
  thumb.appendChild(img);

  if (result.outlier_score != null) {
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
  title.href = href;
  title.target = "_blank";
  title.rel = "noopener noreferrer";
  title.textContent = result.title;

  const meta = document.createElement("p");
  meta.className = "card-meta";
  meta.textContent = [result.channel, formatViews(result.views)]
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

  const similarBtn = document.createElement("button");
  similarBtn.type = "button";
  similarBtn.textContent = "Similar";
  similarBtn.addEventListener("click", () => runSimilar(result.video_id, result.title));

  const detailBtn = document.createElement("button");
  detailBtn.type = "button";
  detailBtn.textContent = "Details";
  detailBtn.addEventListener("click", () => openDetail(result));

  actions.append(similarBtn, detailBtn);
  body.append(title, meta);
  if (reasons.childNodes.length) body.append(reasons);
  body.append(actions);
  card.append(thumb, body);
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
    signal: state.abort.signal,
    ...extra,
  };
}

async function fetchPage(extra = {}) {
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
    showImagePreview(file, url);
    await runImageSearch(file);
  } catch (error) {
    setUploadError(error?.message || "That image could not be used.");
  }
}

async function runImageSearch(file) {
  state.imageSearch = true;
  state.imageFile = file;
  state.query = "";
  state.similarId = "";
  state.similarTitle = "";
  input.value = "";
  writeUrl();
  syncFilterControls();
  await startSearch();
}

async function runSearch(query) {
  const q = query.trim();
  clearImageSearch();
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
}

async function runSimilar(videoId, title = "") {
  clearImageSearch();
  setUploadError("");
  state.similarId = videoId;
  state.similarTitle = title;
  state.query = "";
  writeUrl();
  syncFilterControls();
  input.value = title ? `Similar to: ${title}` : `Similar to ${videoId}`;
  await startSearch();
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

  try {
    const payload = await fetchPage();
    grid.innerHTML = "";
    state.searchId = payload.search_id;
    state.nextCursor = payload.next_cursor;
    appendResults(payload.results || []);

    if (!state.results.length) {
      toolbar.hidden = false;
      resultMeta.textContent = "";
      setStatus(
        activeFilterCount()
          ? "No matches for these filters. Clear filters or try a different description."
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
  if (state.loading || state.loadingMore || state.pageError) return;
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

const params = new URLSearchParams(window.location.search);
const initialSort = params.get("sort");
if (initialSort === "outlier" || initialSort === "match") {
  state.sort = initialSort;
  sortSelect.value = initialSort;
}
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
if (activeFilterCount()) state.filtersOpen = true;
renderFilterPanel();

const similar = params.get("similar");
const query = params.get("q");
if (similar) runSimilar(similar);
else if (query) runSearch(query);
else input.focus();
