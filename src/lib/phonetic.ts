/**
 * Phonetic typing and forgiving text matching.
 *
 * Readers without a Telugu keyboard type English letters ("ramayanam"); the
 * Worker's /api/suggest turns one such word into Telugu spellings. These
 * helpers find the Latin word being typed, fetch its spellings (debounced),
 * and compare Telugu text loosely, so a spelling Google offers (భగవద్గిత)
 * still finds the printed one (భగవద్గీత).
 */
import { useEffect, useState } from "react";
import { cachedSuggest, suggest } from "./api";

/** What /api/suggest accepts: 1–40 Latin letters. */
export const LATIN_WORD = /^[A-Za-z]{1,40}$/;

const TELUGU = /[\u0C00-\u0C7F]/;

export function hasTelugu(text: string): boolean {
  return TELUGU.test(text);
}

/** The word at the end of the text when it is Latin letters only (the word being typed). */
export function trailingLatinWord(text: string): { word: string; start: number } | null {
  const match = /([A-Za-z]{1,40})$/.exec(text);
  if (!match) return null;
  const start = match.index;
  // "abc123def" is not a word the suggester can take.
  if (start > 0 && !/\s/.test(text[start - 1])) return null;
  return { word: match[1], start };
}

/** Distinct Latin-only words of the text, in order. */
export function latinWords(text: string): string[] {
  return [...new Set(text.split(/\s+/).filter((w) => LATIN_WORD.test(w)).map((w) => w.toLowerCase()))];
}

/**
 * Same as phoneticKey() in worker/src/suggest.ts: a spelling-tolerant key for
 * Latin letters ("swamy", "svaami" and "swami" all give "svami").
 */
export function phoneticKey(latin: string): string {
  return latin
    .toLowerCase()
    .replace(/[^a-z]/g, "")
    .replace(/chh|ch/g, "c")
    .replace(/([kgjtdpb])h/g, "$1")
    .replace(/sh/g, "s")
    .replace(/w/g, "v")
    .replace(/z/g, "j")
    .replace(/q/g, "k")
    .replace(/x/g, "ks")
    .replace(/f/g, "p")
    .replace(/ee/g, "i")
    .replace(/oo/g, "u")
    .replace(/y$/, "i")
    .replace(/([aeiou])y([aeiou])/g, "$1$2")
    .replace(/(.)\1+/g, "$1");
}

/**
 * Telugu letters that readers (and transliteration) mix up, folded together:
 * long and short vowels, aspirated and plain consonants, ణ/న, ళ/ల, శ/ష/స.
 * Used on both sides of a comparison, never shown.
 */
const TELUGU_FOLD: Record<string, string> = {
  "\u0C3E": "", // ా
  "\u0C40": "\u0C3F", // ీ → ి
  "\u0C42": "\u0C41", // ూ → ు
  "\u0C44": "\u0C43", // ౄ → ృ
  "\u0C47": "\u0C46", // ే → ె
  "\u0C4B": "\u0C4A", // ో → ొ
  "\u0C06": "\u0C05", // ఆ → అ
  "\u0C08": "\u0C07", // ఈ → ఇ
  "\u0C0A": "\u0C09", // ఊ → ఉ
  "\u0C0F": "\u0C0E", // ఏ → ఎ
  "\u0C13": "\u0C12", // ఓ → ఒ
  "\u0C16": "\u0C15", // ఖ → క
  "\u0C18": "\u0C17", // ఘ → గ
  "\u0C1B": "\u0C1A", // ఛ → చ
  "\u0C1D": "\u0C1C", // ఝ → జ
  "\u0C20": "\u0C1F", // ఠ → ట
  "\u0C22": "\u0C21", // ఢ → డ
  "\u0C25": "\u0C24", // థ → త
  "\u0C27": "\u0C26", // ధ → ద
  "\u0C2B": "\u0C2A", // ఫ → ప
  "\u0C2D": "\u0C2C", // భ → బ
  "\u0C23": "\u0C28", // ణ → న
  "\u0C33": "\u0C32", // ళ → ల
  "\u0C36": "\u0C38", // శ → స
  "\u0C37": "\u0C38", // ష → స
  "\u0C31": "\u0C30", // ఱ → ర
};

const foldCache = new Map<string, string>();
const WORD_CHAR = /[\p{L}\p{N}\p{M}]/u;

/** Lower-cased, spaces/punctuation/ZWNJ removed, Telugu folded: for "contains" checks. */
export function foldText(text: string): string {
  const hit = foldCache.get(text);
  if (hit !== undefined) return hit;
  let out = "";
  for (const ch of text.normalize("NFC").toLowerCase()) {
    if (ch in TELUGU_FOLD) out += TELUGU_FOLD[ch];
    else if (WORD_CHAR.test(ch)) out += ch;
  }
  if (foldCache.size > 20_000) foldCache.clear();
  foldCache.set(text, out);
  return out;
}

/**
 * A predicate for a filter text: every word must be found in one of the
 * haystacks. A Latin word matches English text (glosses, ids) directly or by
 * its phonetic key, or Telugu text through one of its suggested spellings.
 */
export type Matcher = ((haystacks: ReadonlyArray<string | undefined | null>) => boolean) | null;

export function makeMatcher(text: string, spellings: ReadonlyMap<string, readonly string[]>): Matcher {
  const words = text.trim().split(/\s+/).filter(Boolean);
  if (words.length === 0) return null;
  const tests = words.map((word) => {
    if (LATIN_WORD.test(word)) {
      const lower = word.toLowerCase();
      const key = phoneticKey(lower);
      const telugu = (spellings.get(lower) ?? []).map(foldText).filter(Boolean);
      return (hay: string, folded: string) =>
        hay.toLowerCase().includes(lower) ||
        (key.length >= 3 && phoneticKey(hay).includes(key)) ||
        telugu.some((te) => folded.includes(te));
    }
    const folded = foldText(word);
    return (_hay: string, hayFolded: string) => folded !== "" && hayFolded.includes(folded);
  });
  return (haystacks) => {
    const prepared = haystacks.filter((h): h is string => !!h).map((h) => [h, foldText(h)] as const);
    return tests.every((test) => prepared.some(([hay, folded]) => test(hay, folded)));
  };
}

/**
 * Telugu spellings for the Latin words of a filter text, fetched after the
 * reader stops typing (250 ms) and kept for the visit. Failures are ignored:
 * the filter then matches English text only.
 */
export function useLatinSpellings(text: string, delay = 250): ReadonlyMap<string, readonly string[]> {
  const [map, setMap] = useState<ReadonlyMap<string, readonly string[]>>(new Map());
  const words = latinWords(text).slice(0, 4);
  const key = words.join(" ");

  useEffect(() => {
    const wanted = key ? key.split(" ") : [];
    const known = new Map<string, readonly string[]>();
    const missing: string[] = [];
    for (const word of wanted) {
      const hit = cachedSuggest(word);
      if (hit) known.set(word, hit);
      else if (word.length >= 2) missing.push(word);
    }
    setMap(known);
    if (missing.length === 0) return;
    const controller = new AbortController();
    const timer = window.setTimeout(() => {
      void Promise.all(
        missing.map((word) =>
          suggest(word, controller.signal)
            .then((values) => [word, values] as const)
            .catch(() => [word, [] as string[]] as const),
        ),
      ).then((pairs) => {
        if (controller.signal.aborted) return;
        setMap(new Map([...known, ...pairs]));
      });
    }, delay);
    return () => {
      controller.abort();
      window.clearTimeout(timer);
    };
  }, [key, delay]);

  return map;
}
