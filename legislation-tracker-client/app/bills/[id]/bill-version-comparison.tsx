"use client";
import { Dropdown } from "@/app/components/FilterControls";
import LoadingSpinner from "@/app/components/LoadingSpinner";

import { useEffect, useRef, useState } from "react";
import Link from "next/link";
import { StableResults } from "@/app/components/StableResults";
import {
  compareBillDocuments,
  compareBillDocumentPassages,
  type BillDocumentItem,
  type DocumentComparison,
  type DocumentSectionComparison,
} from "@/lib/api";
import { buildDiffBlocks, type DiffSegment } from "@/lib/text-diff";
import styles from "./bill-version-comparison.module.css";

const PAGE_SIZE = 5;

type DiffViewMode = "inline" | "split";

function sectionLabel(key: string) {
  return key
    .split("/")
    .map(part => part.replace(/#\d+/g, "").replace(/^sec\.\s*/i, "Section "))
    .filter((part, index, parts) => index === 0 || part !== parts[index - 1])
    .join(" · ");
}

function opBadgeLabel(op: "added" | "removed" | "modified") {
  if (op === "added") return "Added";
  if (op === "removed") return "Removed";
  return "Modified";
}

function summaryText(comparison: DocumentComparison) {
  const total = comparison.sections.length;
  if (!total) return null;
  let modified = 0;
  let added = 0;
  let removed = 0;
  for (const s of comparison.sections) {
    if (s.operation === "added") added += 1;
    else if (s.operation === "removed") removed += 1;
    else modified += 1;
  }
  const parts = [`${total} ${total === 1 ? "section" : "sections"} changed`];
  if (modified) parts.push(`${modified} modified`);
  if (added) parts.push(`${added} added`);
  if (removed) parts.push(`${removed} removed`);
  return parts.join(" · ");
}

function InlineSegments({ segments }: { segments: DiffSegment[] }) {
  return (
    <p className={styles.prose}>
      {segments.map((seg, idx) =>
        seg.type === "delete" ? (
          <del key={idx} className={styles.del}>{seg.text}</del>
        ) : seg.type === "insert" ? (
          <ins key={idx} className={styles.ins}>{seg.text}</ins>
        ) : (
          <span key={idx}>{seg.text}</span>
        ),
      )}
    </p>
  );
}

function SplitSideSegments({ segments, side }: { segments: DiffSegment[]; side: "before" | "after" }) {
  return (
    <p className={styles.prose}>
      {segments.map((seg, idx) => {
        if (side === "before") {
          if (seg.type === "insert") return null;
          return seg.type === "delete"
            ? <del key={idx} className={styles.del}>{seg.text}</del>
            : <span key={idx}>{seg.text}</span>;
        }
        if (seg.type === "delete") return null;
        return seg.type === "insert"
          ? <ins key={idx} className={styles.ins}>{seg.text}</ins>
          : <span key={idx}>{seg.text}</span>;
      })}
    </p>
  );
}

function SectionCard({
  section,
  sectionOp,
  view,
  before,
  after,
}: {
  section: DocumentSectionComparison;
  sectionOp: "added" | "removed" | "modified";
  view: DiffViewMode;
  before: BillDocumentItem;
  after: BillDocumentItem;
}) {
  const title = sectionLabel(section.section_key);
  const allBlocks = section.operations.flatMap(op => buildDiffBlocks(op.before, op.after));
  const pureAdded = sectionOp === "added" || (allBlocks.length > 0 && allBlocks.every(b => b.kind === "added"));
  const pureRemoved = sectionOp === "removed" || (allBlocks.length > 0 && allBlocks.every(b => b.kind === "removed"));

  return (
    <section className={styles.card} aria-label={title}>
      <header className={styles.cardHeader}>
        <h4 className={styles.cardTitle}>{title}</h4>
        <span className={styles.badge} data-op={sectionOp}>{opBadgeLabel(sectionOp)}</span>
      </header>

      {!allBlocks.length ? (
        <div className={styles.cardBody}>
          <p className={styles.note}>No changed passages are available for this section.</p>
        </div>
      ) : pureAdded ? (
        <div className={styles.cardBody}>
          <div className={styles.addedBlock}>
            {allBlocks.map((block, index) =>
              block.kind === "added" ? (
                <p key={index} className={styles.prose}>{block.lines.join("\n")}</p>
              ) : null,
            )}
          </div>
        </div>
      ) : pureRemoved ? (
        <div className={styles.cardBody}>
          <div className={styles.removedBlock}>
            {allBlocks.map((block, index) =>
              block.kind === "removed" ? (
                <p key={index} className={styles.prose}>{block.lines.join("\n")}</p>
              ) : null,
            )}
          </div>
        </div>
      ) : view === "inline" ? (
        <div className={styles.cardBody}>
          {allBlocks.map((block, index) =>
            block.kind === "modified" ? (
              <InlineSegments key={index} segments={block.segments} />
            ) : block.kind === "added" ? (
              <div key={index} className={styles.addedBlock}>
                <p className={styles.prose}>{block.lines.join("\n")}</p>
              </div>
            ) : (
              <div key={index} className={styles.removedBlock}>
                <p className={styles.prose}>{block.lines.join("\n")}</p>
              </div>
            ),
          )}
        </div>
      ) : (
        <div className={styles.splitGrid}>
          <div className={styles.splitCol}>
            <p className={styles.splitLabel}>Before · {before.version_label}</p>
            {allBlocks.some(b => b.kind !== "added") ? (
              allBlocks.map((block, index) =>
                block.kind === "modified" ? (
                  <SplitSideSegments key={index} segments={block.segments} side="before" />
                ) : block.kind === "removed" ? (
                  <div key={index} className={styles.removedBlock}>
                    <p className={styles.prose}>{block.lines.join("\n")}</p>
                  </div>
                ) : null,
              )
            ) : (
              <p className={styles.splitEmpty}>Not in this version.</p>
            )}
          </div>
          <div className={styles.splitCol}>
            <p className={styles.splitLabel}>After · {after.version_label}</p>
            {allBlocks.some(b => b.kind !== "removed") ? (
              allBlocks.map((block, index) =>
                block.kind === "modified" ? (
                  <SplitSideSegments key={index} segments={block.segments} side="after" />
                ) : block.kind === "added" ? (
                  <div key={index} className={styles.addedBlock}>
                    <p className={styles.prose}>{block.lines.join("\n")}</p>
                  </div>
                ) : null,
              )
            ) : (
              <p className={styles.splitEmpty}>Removed in this version.</p>
            )}
          </div>
        </div>
      )}

      {section.truncated && (
        <p className={styles.cardNotice}>
          Only part of this section’s changes is shown. Read both full versions for the remaining text.
        </p>
      )}
    </section>
  );
}

function ComparisonResults({
  billId,
  before,
  after,
  view,
}: {
  billId: number;
  before: BillDocumentItem;
  after: BillDocumentItem;
  view: DiffViewMode;
}) {
  const [comparison, setComparison] = useState<DocumentComparison | null>(null);
  const [sections, setSections] = useState<DocumentSectionComparison[] | null>(null);
  const [error, setError] = useState<string | null>(null);
  const [page, setPage] = useState(0);
  const [shownPage, setShownPage] = useState(0);
  const [loading, setLoading] = useState(true);
  const [retry, setRetry] = useState(0);
  const pageCache = useRef(new Map<number, DocumentSectionComparison[]>());

  useEffect(() => {
    let cancelled = false;
    if (comparison) return;
    setError(null);
    compareBillDocuments(billId, before.id, after.id)
      .then(result => { if (!cancelled) setComparison(result); })
      .catch(() => { if (!cancelled) { setError("Comparison unavailable. Please retry."); setLoading(false); } });
    return () => { cancelled = true; };
  }, [billId, before.id, after.id, retry, comparison]);

  useEffect(() => {
    let cancelled = false;
    setLoading(true);
    setError(null);
    if (comparison) {
      const cached = pageCache.current.get(page);
      (cached
        ? Promise.resolve(cached)
        : compareBillDocumentPassages(
            billId,
            before.id,
            after.id,
            comparison.sections.slice(page * PAGE_SIZE, (page + 1) * PAGE_SIZE).map(s => s.section_key),
          ))
        .then(results => {
          if (!cancelled) {
            pageCache.current.set(page, results);
            setSections(results);
            setShownPage(page);
          }
        })
        .catch(() => { if (!cancelled) setError("Changed passages unavailable. Please retry."); })
        .finally(() => { if (!cancelled) setLoading(false); });
    }
    return () => { cancelled = true; };
  }, [comparison, page, billId, before.id, after.id, retry]);

  const pages = Math.ceil((comparison?.sections.length ?? 0) / PAGE_SIZE);
  const opByKey = new Map(comparison?.sections.map(s => [s.section_key, s.operation]) ?? []);
  const summary = comparison ? summaryText(comparison) : null;

  return (
    <div className={styles.wrap}>
      <div className={styles.versionLinks}>
        <span>{summary ?? "Exact bill text changes"}</span>
        <div className={styles.versionLinksGroup}>
          <Link href={`/documents/${before.id}`}>Read full before version</Link>
          <Link href={`/documents/${after.id}`}>Read full after version</Link>
        </div>
      </div>

      <StableResults page={shownPage} busy={loading} label="Changed passages" reserveHeight={pages > 1}>
        {error && (
          <div role="alert" className="space-y-2 text-sm text-red-700">
            <p>{error}</p>
            <button className={styles.button} disabled={loading} onClick={() => setRetry(value => value + 1)}>
              Retry comparison
            </button>
          </div>
        )}
        <LoadingSpinner active={(!comparison || !sections) && !error} label="Loading changed passages…" />
        {comparison && sections && (
          <div className={styles.sectionList}>
            {comparison.truncated && (
              <p role="note" className={styles.warning}>
                This comparison is incomplete. Only part of the bill text or its changes could be compared. Read both full versions for the complete text.
              </p>
            )}
            {comparison.fallback && (
              <p className={styles.note}>
                Section headings could not be matched reliably; changes are grouped by text instead.
              </p>
            )}
            {!comparison.sections.length && (
              <p className={styles.note}>
                {comparison.truncated
                  ? "No changes were found in the portion compared."
                  : "No text changes were found between these versions."}
              </p>
            )}
            {sections.map(section => (
              <SectionCard
                key={section.section_key}
                section={section}
                sectionOp={opByKey.get(section.section_key) ?? "modified"}
                view={view}
                before={before}
                after={after}
              />
            ))}
          </div>
        )}
      </StableResults>

      {comparison && pages > 1 && (
        <nav aria-label="Comparison pages" className={styles.pager}>
          <button
            className={styles.button}
            disabled={loading || shownPage === 0}
            onClick={() => { if (page === shownPage - 1) setRetry(v => v + 1); else setPage(shownPage - 1); }}
          >
            Prev
          </button>
          <span className={styles.pagerText}>
            Sections {shownPage * PAGE_SIZE + 1}–{Math.min((shownPage + 1) * PAGE_SIZE, comparison.sections.length)} of {comparison.sections.length}
          </span>
          <button
            className={styles.button}
            disabled={loading || !sections || shownPage + 1 >= pages}
            onClick={() => { if (page === shownPage + 1) setRetry(v => v + 1); else setPage(shownPage + 1); }}
          >
            Next
          </button>
        </nav>
      )}
    </div>
  );
}

export default function BillVersionComparison({
  billId,
  documents,
  initialPair,
}: {
  billId: number;
  documents: BillDocumentItem[];
  initialPair: [BillDocumentItem, BillDocumentItem] | null;
}) {
  const [open, setOpen] = useState(false);
  const [view, setView] = useState<DiffViewMode>("inline");
  const [beforeId, setBeforeId] = useState<number | undefined>(initialPair?.[0].id ?? documents[0]?.id);
  const [afterId, setAfterId] = useState<number | undefined>(initialPair?.[1].id ?? documents[1]?.id);
  const before = documents.find(doc => doc.id === beforeId);
  const after = documents.find(doc => doc.id === afterId);

  function toggleComparison() {
    if (!open && (!before || !after || before.id === after.id)) {
      const first = documents.find(doc => doc.id === initialPair?.[0].id) ?? documents[0];
      const second = documents.find(doc => doc.id === initialPair?.[1].id && doc.id !== first?.id)
        ?? documents.find(doc => doc.id !== first?.id);
      setBeforeId(first?.id);
      setAfterId(second?.id);
    }
    setOpen(!open);
  }

  return (
    <div className={styles.wrap}>
      <div className={styles.topBar}>
        <div>
          <h3 className={styles.heading}>Compare versions</h3>
          {documents.length < 2 && (
            <p className={styles.note}>
              A comparison will be available when at least two bill text versions are available.
            </p>
          )}
        </div>
        <button className={styles.button} disabled={documents.length < 2} aria-expanded={open} onClick={toggleComparison}>
          {open ? "Close comparison" : "Compare versions"}
        </button>
      </div>

      {open && (
        <>
          <div className={styles.controlsBar}>
            <div className={styles.pickers}>
              <label className={styles.pickerLabel}>
                <span>Before version</span>
                <Dropdown value={beforeId} onChange={event => setBeforeId(Number(event.target.value))}>
                  {documents.map(doc => (
                    <option key={doc.id} value={doc.id}>
                      {doc.version_label}{doc.is_active_version ? " (current)" : ""} · Document {doc.id}
                    </option>
                  ))}
                </Dropdown>
              </label>
              <span className={styles.arrow} aria-hidden="true">→</span>
              <label className={styles.pickerLabel}>
                <span>After version</span>
                <Dropdown value={afterId} onChange={event => setAfterId(Number(event.target.value))}>
                  {documents.map(doc => (
                    <option key={doc.id} value={doc.id}>
                      {doc.version_label}{doc.is_active_version ? " (current)" : ""} · Document {doc.id}
                    </option>
                  ))}
                </Dropdown>
              </label>
            </div>

            <div className={styles.segment} role="group" aria-label="Diff layout">
              <button type="button" aria-pressed={view === "inline"} onClick={() => setView("inline")}>
                Inline
              </button>
              <button type="button" aria-pressed={view === "split"} onClick={() => setView("split")}>
                Side by side
              </button>
            </div>
          </div>

          {before && after && before.id !== after.id ? (
            <ComparisonResults key={`${before.id}:${after.id}`} billId={billId} before={before} after={after} view={view} />
          ) : (
            <p className={styles.note}>Choose two different versions.</p>
          )}
        </>
      )}
    </div>
  );
}
