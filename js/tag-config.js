/**
 * Thumbnail tag vocabulary.
 *
 * Filter chips and the details dialog both render from these lists.
 * Add, rename, or remove a type here only. Values are the slugs sent to
 * the API as curiosity_type and scroll_stopper, and returned on each
 * result as curiosity_types and scroll_stoppers.
 */

export const CURIOSITY_TYPES = [
  {
    value: "moment",
    label: "Moment",
    description:
      "Shows the instant right before a powerful reaction, so the viewer wants to know what happened before, during, and after it.",
  },
  {
    value: "story",
    label: "Story",
    description:
      "Sets up a narrative with tension or a question, so the viewer wants to know what happens next.",
  },
  {
    value: "result",
    label: "Result",
    description:
      'Shows a desired result, such as a finished product or a skill, which raises "How did they do it?"',
  },
  {
    value: "transformation",
    label: "Transformation",
    description:
      "Shows a desired result together with the starting state, like a before-and-after. The viewer wants to know how they got from point A to point B.",
  },
  {
    value: "novelty",
    label: "Novelty",
    description:
      "Shows something never seen before, either awe-inspiring or weird and unexpected.",
  },
];

export const SCROLL_STOPPERS = [
  { value: "face", label: "Face" },
  { value: "large_face", label: "Large face" },
  { value: "recognizable_face", label: "Recognizable face" },
  { value: "familiar_interface", label: "Familiar interface" },
  { value: "big_round_number", label: "Big round number" },
  { value: "money", label: "Money" },
  { value: "danger_or_movement", label: "Danger or movement" },
  { value: "strong_emotion", label: "Strong emotion" },
  { value: "bright_colors", label: "Bright colors" },
  { value: "visually_pleasing", label: "Something visually pleasing" },
];

export const FILTER_GROUPS = [
  {
    param: "curiosity_type",
    field: "curiosity_types",
    label: "Thumbnail type",
    hint: "Match any selected type",
    options: CURIOSITY_TYPES,
  },
  {
    param: "scroll_stopper",
    field: "scroll_stoppers",
    label: "Scroll stoppers",
    hint: "Match any selected stopper. Both groups must match.",
    options: SCROLL_STOPPERS,
  },
];

const OPTION_INDEX = new Map();
for (const group of FILTER_GROUPS) {
  for (const option of group.options) {
    OPTION_INDEX.set(`${group.field}:${option.value}`, option);
    OPTION_INDEX.set(option.value, option);
  }
}

export function formatTagSlug(slug) {
  return String(slug || "")
    .replace(/[_-]+/g, " ")
    .trim()
    .replace(/\b\w/g, (char) => char.toUpperCase());
}

export function tagLabel(slug, field) {
  const key = String(slug || "");
  const option = (field && OPTION_INDEX.get(`${field}:${key}`)) || OPTION_INDEX.get(key);
  return option?.label || formatTagSlug(key);
}

export function knownValues(options) {
  return new Set((options || []).map((option) => option.value));
}

export function parseSlugList(raw, allowed) {
  const values = String(raw || "")
    .split(",")
    .map((item) => item.trim().toLowerCase())
    .filter(Boolean);
  const unique = [...new Set(values)];
  if (!allowed) return unique;
  return unique.filter((value) => allowed.has(value));
}
