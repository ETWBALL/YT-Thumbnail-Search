/**
 * Fixture search used when config.mode !== "live".
 * Real YouTube video IDs so thumbnails load from i.ytimg.com.
 * Query "simulate error" forces the error state for UI review.
 */

import { config } from "./config.js";

const CATALOG = [
  {
    video_id: "86hXlxEx6Xw",
    title: "How to Make a Viral Before & After YouTube Thumbnail in Canva!",
    channel: "Saqib A. Najmi",
    views: 84200,
    ocr_text: "BEFORE AFTER SUBSCRIBERS 80 55K",
    outlier_score: 4.1,
    tags: ["before", "after", "split", "subscribers", "graph"],
  },
  {
    video_id: "mP7p9QTayXk",
    title: "-145 Pound Weight Loss Transformation. Before and After Photos/Videos",
    channel: "Felicia Keathley",
    views: 16900000,
    ocr_text: "BEFORE AFTER -145 TRANSFORMATION",
    outlier_score: 8.6,
    tags: ["before", "after", "split", "transformation"],
  },
  {
    video_id: "KOnnivKU1PU",
    title: "I transformed in 6 Months on Mounjaro: The Honest Review (With Before & After Photos)",
    channel: "FatOldClimber",
    views: 412000,
    ocr_text: "Mounjaro Before After Incredible results in 6 months",
    outlier_score: 5.3,
    tags: ["before", "after", "split", "transformation"],
  },
  {
    video_id: "RZ2XJXFLQcY",
    title: "Realistic 90 Day Weight Loss Transformation (new thumbnail)",
    channel: "Beardy Day Freedom",
    views: 228000,
    ocr_text: "-30 LBS",
    outlier_score: 3.2,
    tags: ["before", "after", "split", "transformation"],
  },
  {
    video_id: "eLh9aqnzwq0",
    title: "SHOCKING DIY WHOLE HOME RENOVATION! With Before And After In Every Room & Outside",
    channel: "Abbotts At Home - DIY",
    views: 1900000,
    ocr_text: "BYE BYE 1990's With Purchase & Sales Price",
    outlier_score: 6.4,
    tags: ["before", "after", "split", "kitchen", "renovation"],
  },
  {
    video_id: "DZi9okLA8No",
    title: "Making a Viral YouTube Thumbnail in 2 Minutes | (Before & After)",
    channel: "SuminCreates",
    views: 67300,
    ocr_text: "Thumbnail in 2 min? LEVEL UP become unrecognisable",
    outlier_score: 2.4,
    tags: ["before", "after", "split", "thumbnail"],
  },
  {
    video_id: "jSJhJ8SUQ5I",
    title: "13 UNIQUE FACTS ABOUT BLACK CATS!",
    channel: "KittyTips",
    views: 156000,
    ocr_text: "THEY ARE NOT LIKE OTHER CATS",
    outlier_score: 3.8,
    tags: ["black", "cat", "animal"],
  },
  {
    video_id: "UT19UGjuoQc",
    title: "9 SURPRISING FACTS ABOUT BLACK CATS!",
    channel: "The Curious Cat",
    views: 42100,
    ocr_text: "THEY ARE NOT LIKE OTHER CATS",
    outlier_score: 2.1,
    tags: ["black", "cat", "animal"],
  },
  {
    video_id: "WVOVKHQ0N4I",
    title: "Are Black Cats Unlucky? - Simon's Cat | LOGIC #13",
    channel: "Simon's Cat",
    views: 2100000,
    ocr_text: "LUCKY OR UNLUCKY?",
    outlier_score: 1.7,
    tags: ["black", "cat", "animal", "cartoon"],
  },
  {
    video_id: "azMdQfAJwTA",
    title: "How the Black Cat Became a Symbol of Bad Luck",
    channel: "Fireside Fables",
    views: 98000,
    ocr_text: "Witch's familiar?",
    outlier_score: 2.9,
    tags: ["black", "cat", "animal", "witch"],
  },
  {
    video_id: "-XJMGhf6mNA",
    title: "Funny BLACK cat video compilation - It's HARD to Hold your LAUGH",
    channel: "Tiger Funnies",
    views: 5400000,
    ocr_text: "",
    outlier_score: 7.2,
    tags: ["black", "cat", "animal"],
  },
  {
    video_id: "bnvbzb4943k",
    title: "Cute Black Kittens Compilation - Cutest Video!",
    channel: "Somm37",
    views: 35400,
    ocr_text: "",
    outlier_score: 1.4,
    tags: ["black", "cat", "kitten", "animal"],
  },
  {
    video_id: "-1jNcNvhUhU",
    title: "When Black Cats Are Too Cute to Resist!",
    channel: "Evolving Friends",
    views: 188000,
    ocr_text: "4K ULTRAHD",
    outlier_score: 2.6,
    tags: ["black", "cat", "animal"],
  },
  {
    video_id: "I6GV2gzSWgY",
    title: "Black Cats! #2 --- CAT COMPILATION",
    channel: "CatVid Repository",
    views: 760000,
    ocr_text: "Black Cats",
    outlier_score: 3.5,
    tags: ["black", "cat", "animal"],
  },
  {
    video_id: "wGenxbNW3vY",
    title: "Money Falling from the Sky - Free Background Loop",
    channel: "zfootage",
    views: 1200000,
    ocr_text: "",
    outlier_score: 4.8,
    tags: ["money", "falling", "sky", "cash", "dollars"],
  },
  {
    video_id: "LaQjJKTDtf0",
    title: "Dollars Falling Down Background Video - Wealth Visualization Money Falling",
    channel: "Motion stock",
    views: 89000,
    ocr_text: "",
    outlier_score: 2.2,
    tags: ["money", "falling", "sky", "cash", "dollars"],
  },
  {
    video_id: "llmaU4jBTqQ",
    title: "Dollars Money Falling Free Background Animation Loop footage Motion Graphic Video VFX",
    channel: "Karen Hovsepyan",
    views: 64000,
    ocr_text: "",
    outlier_score: 1.9,
    tags: ["money", "falling", "sky", "cash", "dollars"],
  },
  {
    video_id: "6cT-5TxrmmE",
    title: "Free Falling of One American Dollars Rain Money Rain on green screen Background",
    channel: "Motion Made",
    views: 143000,
    ocr_text: "",
    outlier_score: 2.7,
    tags: ["money", "falling", "sky", "cash", "dollars"],
  },
  {
    video_id: "D5nL8ktsZ7g",
    title: "copyright free Dollar Money stacks falling green screen effect",
    channel: "Zahid Official tech",
    views: 2700,
    ocr_text: "",
    outlier_score: 1.1,
    tags: ["money", "cash", "dollars", "stacks"],
  },
  {
    video_id: "ktyJIj6i4Qw",
    title: "If You Can Carry $1,000,000 You Keep It!",
    channel: "MrBeast",
    views: 148000000,
    ocr_text: "",
    outlier_score: 9.4,
    tags: ["money", "cash", "dollars", "stacks"],
  },
  {
    video_id: "ORUX1lHbOa8",
    title: "I Opened A FREE BANK",
    channel: "MrBeast",
    views: 92000000,
    ocr_text: "BEAST BANK OPEN $ FREE $ MONEY",
    outlier_score: 6.8,
    tags: ["money", "cash", "bank"],
  },
];

const STOPWORDS = new Set([
  "a",
  "an",
  "the",
  "of",
  "and",
  "or",
  "in",
  "on",
  "with",
  "from",
  "to",
  "for",
]);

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

function scoreItem(item, tokens) {
  if (!tokens.length) return null;
  const visualHay = `${item.tags.join(" ")} ${item.title}`.toLowerCase();
  const textHay = String(item.ocr_text || "").toLowerCase();
  let visualHits = 0;
  let textHits = 0;

  for (const token of tokens) {
    const inVisual = visualHay.includes(token);
    const inText = textHay.includes(token);
    if (inVisual) visualHits += 1;
    if (inText) textHits += 1;
  }

  if (!visualHits && !textHits) return null;

  const coverage = (visualHits + textHits) / (tokens.length * 2);
  const match =
    visualHits && textHits ? "both" : textHits ? "text" : "visual";
  const score = Math.min(0.99, 0.45 + coverage * 0.5 + visualHits * 0.04);

  return { match, score };
}

function toResult(item, extra) {
  return {
    video_id: item.video_id,
    title: item.title,
    channel: item.channel,
    views: item.views,
    ocr_text: item.ocr_text,
    outlier_score: item.outlier_score,
    score: extra.score,
    match: extra.match,
  };
}

function applySort(results, sort) {
  if (sort === "outlier") {
    return [...results].sort(
      (a, b) => (b.outlier_score || 0) - (a.outlier_score || 0),
    );
  }
  return [...results].sort((a, b) => (b.score || 0) - (a.score || 0));
}

export async function mockSearch(query, { limit, sort, signal } = {}) {
  await delay(config.mockDelayMs, signal);
  if (/^simulate error$/i.test(query.trim())) {
    throw new Error("Search failed. The mock API was asked to simulate an error.");
  }

  const tokens = tokenize(query);
  const ranked = [];
  for (const item of CATALOG) {
    const scored = scoreItem(item, tokens);
    if (scored) ranked.push(toResult(item, scored));
  }

  return { results: applySort(ranked, sort).slice(0, limit) };
}

export async function mockSimilar(videoId, { limit, sort, signal } = {}) {
  await delay(config.mockDelayMs, signal);
  const source = CATALOG.find((item) => item.video_id === videoId);
  if (!source) return { results: [] };

  const sourceTags = new Set(source.tags);
  const ranked = CATALOG.filter((item) => item.video_id !== videoId)
    .map((item) => {
      const overlap = item.tags.filter((tag) => sourceTags.has(tag)).length;
      if (!overlap) return null;
      return toResult(item, {
        match: "visual",
        score: Math.min(0.98, 0.5 + overlap * 0.12),
      });
    })
    .filter(Boolean);

  return { results: applySort(ranked, sort).slice(0, limit) };
}

export function mockCatalogItem(videoId) {
  return CATALOG.find((item) => item.video_id === videoId) || null;
}
