import { isMockMode } from "./config.js";
import {
  searchSimilar,
  searchThumbnails,
  thumbnailUrl,
  watchUrl,
} from "./api.js";

const form = document.getElementById("search-form");
const input = document.getElementById("search-input");
const chips = document.getElementById("example-chips");
const grid = document.getElementById("results-grid");
const statusEl = document.getElementById("status");
const toolbar = document.getElementById("toolbar");
const resultMeta = document.getElementById("result-meta");
const sortSelect = document.getElementById("sort-select");
const modePill = document.getElementById("mode-pill");
const dialog = document.getElementById("detail-dialog");
const detailImage = document.getElementById("detail-image");
const detailTitle = document.getElementById("detail-title");
const detailChannel = document.getElementById("detail-channel");
const detailOcr = document.getElementById("detail-ocr");
const detailMatch = document.getElementById("detail-match");

const state = {
  query: "",
  similarId: "",
  sort: "match",
  results: [],
  abort: null,
};

modePill.textContent = isMockMode() ? "Mock results" : "Live API";

function formatViews(views) {
  if (views == null) return "";
  if (views >= 1_000_000_000) return `${(views / 1_000_000_000).toFixed(1)}B views`;
  if (views >= 1_000_000) return `${(views / 1_000_000).toFixed(1)}M views`;
  if (views >= 1_000) return `${(views / 1_000).toFixed(1)}K views`;
  return `${views} views`;
}

function matchLabel(match) {
  if (match === "visual") return "Visual";
  if (match === "text") return "Text";
  if (match === "both") return "Visual + text";
  return "";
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
  history.replaceState(null, "", url);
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
  detailMatch.textContent = matchLabel(result.match);
  detailOcr.textContent = result.ocr_text || "No OCR text returned for this thumbnail.";
  dialog.showModal();
}

function renderResults(results) {
  grid.innerHTML = "";
  const fragment = document.createDocumentFragment();

  for (const result of results) {
    const card = document.createElement("article");
    card.className = "card";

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

    if (result.match) {
      const pill = document.createElement("span");
      pill.className = `match-pill ${result.match}`;
      pill.textContent = matchLabel(result.match);
      thumb.appendChild(pill);
    }

    if (result.ocr_text) {
      const ocr = document.createElement("span");
      ocr.className = "ocr-hover";
      ocr.textContent = result.ocr_text;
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

    const actions = document.createElement("div");
    actions.className = "card-actions";

    const similarBtn = document.createElement("button");
    similarBtn.type = "button";
    similarBtn.textContent = "Similar";
    similarBtn.addEventListener("click", () =>
      runSimilar(result.video_id, result.title),
    );

    const detailBtn = document.createElement("button");
    detailBtn.type = "button";
    detailBtn.textContent = "Details";
    detailBtn.addEventListener("click", () => openDetail(result));

    actions.append(similarBtn, detailBtn);
    body.append(title, meta, actions);
    card.append(thumb, body);
    fragment.appendChild(card);
  }

  grid.appendChild(fragment);
}

function sortResults(results) {
  if (state.sort === "outlier") {
    return [...results].sort(
      (a, b) => (b.outlier_score || 0) - (a.outlier_score || 0),
    );
  }
  return results;
}

async function runSearch(query) {
  const q = query.trim();
  state.query = q;
  state.similarId = "";
  input.value = q;
  writeUrl();

  if (!q) {
    state.results = [];
    grid.innerHTML = "";
    toolbar.hidden = true;
    setStatus("");
    return;
  }

  await load(() =>
    searchThumbnails(q, { sort: state.sort, signal: state.abort.signal }),
  );
}

async function runSimilar(videoId, title = "") {
  state.similarId = videoId;
  state.query = "";
  writeUrl();
  input.value = title ? `Similar to: ${title}` : `Similar to ${videoId}`;
  await load(() =>
    searchSimilar(videoId, { sort: state.sort, signal: state.abort.signal }),
  );
}

async function load(fetcher) {
  state.abort?.abort();
  state.abort = new AbortController();
  toolbar.hidden = true;
  setStatus("");
  renderSkeletons();

  try {
    const payload = await fetcher();
    const results = sortResults(payload.results || []);
    state.results = results;
    grid.innerHTML = "";

    if (!results.length) {
      toolbar.hidden = true;
      resultMeta.textContent = "";
      setStatus("No matches. Try a different description or one of the examples.");
      return;
    }

    toolbar.hidden = false;
    const label = state.similarId
      ? `${results.length} similar thumbnail${results.length === 1 ? "" : "s"}`
      : `${results.length} match${results.length === 1 ? "" : "es"}`;
    resultMeta.textContent = label;
    renderResults(results);
  } catch (error) {
    if (error?.name === "AbortError") return;
    grid.innerHTML = "";
    toolbar.hidden = true;
    resultMeta.textContent = "";
    setStatus(
      error?.message || "Something went wrong while searching. Try again.",
      "error",
    );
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
  writeUrl();
  if (state.similarId) runSimilar(state.similarId, input.value.replace(/^Similar to:\s*/, ""));
  else if (state.query) runSearch(state.query);
});

const params = new URLSearchParams(window.location.search);
const initialSort = params.get("sort");
if (initialSort === "outlier" || initialSort === "match") {
  state.sort = initialSort;
  sortSelect.value = initialSort;
}

const similar = params.get("similar");
const query = params.get("q");
if (similar) runSimilar(similar);
else if (query) runSearch(query);
else input.focus();
