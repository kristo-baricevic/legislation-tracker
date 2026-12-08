export interface DiffSegment {
  type: "equal" | "delete" | "insert";
  text: string;
}

export type StructuredDiffBlock =
  | { kind: "modified"; beforeText: string; afterText: string; segments: DiffSegment[] }
  | { kind: "added"; lines: string[] }
  | { kind: "removed"; lines: string[] };

const MAX_LCS_CELLS = 160_000;

function tokenize(text: string): string[] {
  return text.match(/\s+|[^\s]+/g) ?? [];
}

function normalizedWordSet(text: string): Set<string> {
  return new Set(
    (text.toLowerCase().match(/[a-z0-9]{3,}/g) ?? []),
  );
}

function wordOverlapRatio(a: Set<string>, b: Set<string>): number {
  if (a.size === 0 || b.size === 0) return 0;
  let shared = 0;
  for (const word of a) {
    if (b.has(word)) shared += 1;
  }
  return shared / Math.min(a.size, b.size);
}

function mergeAdjacent(segments: DiffSegment[]): DiffSegment[] {
  const merged: DiffSegment[] = [];
  for (const seg of segments) {
    if (!seg.text) continue;
    const prev = merged[merged.length - 1];
    if (prev && prev.type === seg.type) {
      prev.text += seg.text;
    } else {
      merged.push({ ...seg });
    }
  }
  return merged;
}

/**
 * Coalesces whitespace-only `equal` bridges between adjacent edits so replaced
 * phrases read as one clean deletion + insertion instead of word-by-word flicker.
 */
function coalesceChanges(segments: DiffSegment[]): DiffSegment[] {
  const result: DiffSegment[] = [];
  let idx = 0;
  while (idx < segments.length) {
    if (segments[idx].type === "equal") {
      result.push(segments[idx]);
      idx += 1;
      continue;
    }
    let end = idx;
    while (end < segments.length) {
      if (segments[end].type !== "equal") {
        end += 1;
      } else if (
        /^\s+$/.test(segments[end].text) &&
        end + 1 < segments.length &&
        segments[end + 1].type !== "equal"
      ) {
        end += 1;
      } else {
        break;
      }
    }
    let deleted = "";
    let inserted = "";
    for (let k = idx; k < end; k += 1) {
      const seg = segments[k];
      if (seg.type === "delete") deleted += seg.text;
      else if (seg.type === "insert") inserted += seg.text;
      else {
        deleted += seg.text;
        inserted += seg.text;
      }
    }
    if (deleted) result.push({ type: "delete", text: deleted });
    if (deleted && inserted) result.push({ type: "equal", text: " " });
    if (inserted) result.push({ type: "insert", text: inserted });
    idx = end;
  }
  return mergeAdjacent(result);
}

/** Bounded word-level diff preserving original whitespace. */
export function diffWords(beforeText: string, afterText: string): DiffSegment[] {
  if (beforeText === afterText) {
    return beforeText ? [{ type: "equal", text: beforeText }] : [];
  }
  if (!beforeText) return [{ type: "insert", text: afterText }];
  if (!afterText) return [{ type: "delete", text: beforeText }];

  const a = tokenize(beforeText);
  const b = tokenize(afterText);

  let prefix = 0;
  while (prefix < a.length && prefix < b.length && a[prefix] === b[prefix]) {
    prefix += 1;
  }
  let suffix = 0;
  while (
    suffix < a.length - prefix &&
    suffix < b.length - prefix &&
    a[a.length - 1 - suffix] === b[b.length - 1 - suffix]
  ) {
    suffix += 1;
  }

  const midA = a.slice(prefix, a.length - suffix);
  const midB = b.slice(prefix, b.length - suffix);

  const out: DiffSegment[] = [];
  if (prefix > 0) {
    out.push({ type: "equal", text: a.slice(0, prefix).join("") });
  }

  if (midA.length === 0) {
    if (midB.length > 0) out.push({ type: "insert", text: midB.join("") });
  } else if (midB.length === 0) {
    out.push({ type: "delete", text: midA.join("") });
  } else if (midA.length * midB.length > MAX_LCS_CELLS) {
    out.push({ type: "delete", text: midA.join("") });
    out.push({ type: "insert", text: midB.join("") });
  } else {
    const rows = midA.length + 1;
    const cols = midB.length + 1;
    const dp = new Uint16Array(rows * cols);
    for (let i = midA.length - 1; i >= 0; i -= 1) {
      const rowOffset = i * cols;
      const nextOffset = (i + 1) * cols;
      for (let j = midB.length - 1; j >= 0; j -= 1) {
        if (midA[i] === midB[j]) {
          dp[rowOffset + j] = dp[nextOffset + j + 1] + 1;
        } else {
          const down = dp[nextOffset + j];
          const right = dp[rowOffset + j + 1];
          dp[rowOffset + j] = down >= right ? down : right;
        }
      }
    }
    let i = 0;
    let j = 0;
    while (i < midA.length && j < midB.length) {
      if (midA[i] === midB[j]) {
        out.push({ type: "equal", text: midA[i] });
        i += 1;
        j += 1;
      } else if (dp[(i + 1) * cols + j] >= dp[i * cols + j + 1]) {
        out.push({ type: "delete", text: midA[i] });
        i += 1;
      } else {
        out.push({ type: "insert", text: midB[j] });
        j += 1;
      }
    }
    while (i < midA.length) {
      out.push({ type: "delete", text: midA[i] });
      i += 1;
    }
    while (j < midB.length) {
      out.push({ type: "insert", text: midB[j] });
      j += 1;
    }
  }

  if (suffix > 0) {
    out.push({ type: "equal", text: a.slice(a.length - suffix).join("") });
  }

  return coalesceChanges(mergeAdjacent(out));
}

/**
 * Splits a replace/insert/delete operation into readable structured blocks so
 * newly appended sub-clauses render as clean added blocks beneath edited prose.
 */
export function buildDiffBlocks(beforeLines: string[], afterLines: string[]): StructuredDiffBlock[] {
  const before = beforeLines.filter(line => line.trim().length > 0);
  const after = afterLines.filter(line => line.trim().length > 0);
  if (!before.length && !after.length) return [];
  if (!before.length) return [{ kind: "added", lines: after }];
  if (!after.length) return [{ kind: "removed", lines: before }];

  const beforeText = before.join("\n");
  const beforeWords = normalizedWordSet(beforeText);

  // Separate trailing newly-added lines that share almost no vocabulary with `before`
  // (e.g., when a single paragraph `(B)` is split into rewritten `(B)(i)` plus new `(ii)/(I)-(III)`).
  if (after.length > before.length) {
    let splitAt = after.length;
    for (let idx = after.length - 1; idx >= 1; idx -= 1) {
      const ratio = wordOverlapRatio(normalizedWordSet(after[idx]), beforeWords);
      if (ratio < 0.25) {
        splitAt = idx;
      } else {
        break;
      }
    }
    if (splitAt > 0 && splitAt < after.length) {
      const matchedAfter = after.slice(0, splitAt).join(" ");
      const trailingAdded = after.slice(splitAt);
      const matchedRatio = wordOverlapRatio(normalizedWordSet(matchedAfter), beforeWords);
      if (matchedRatio >= 0.35) {
        return [
          {
            kind: "modified",
            beforeText,
            afterText: matchedAfter,
            segments: diffWords(beforeText, matchedAfter),
          },
          { kind: "added", lines: trailingAdded },
        ];
      }
    }
  }

  const afterText = after.join("\n");
  const overallRatio = wordOverlapRatio(normalizedWordSet(afterText), beforeWords);
  if (overallRatio < 0.2) {
    return [
      { kind: "removed", lines: before },
      { kind: "added", lines: after },
    ];
  }

  return [
    {
      kind: "modified",
      beforeText,
      afterText,
      segments: diffWords(beforeText, afterText),
    },
  ];
}
