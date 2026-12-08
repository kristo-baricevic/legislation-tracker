"use client";
import ActionButton from "@/app/components/ActionButton";
import { StableResults } from "@/app/components/StableResults";

import { createContext, useContext, useState, type ReactNode } from "react";
import type { EnhancementCitedSource, ReaderExplanationItem } from "@/lib/api";
import { compatibleReader, resolveReaderExplanation, type ReaderIdentity } from "@/lib/reader-enhancements";
import { useAiGlossary } from "./ai-glossary-context";
import { SourcePopover } from "./source-popover";
import { explanationParagraphs } from "@/lib/reader-copy";
import ReaderText from "@/app/components/ReaderText";

const Identity = createContext<ReaderIdentity | null>(null);
export const ReaderIdentityProvider = Identity.Provider;

export function useCompatibleReader() {
  const { enhancement } = useAiGlossary();
  return compatibleReader(enhancement, useContext(Identity));
}

export function useReaderExplanation(kind: ReaderExplanationItem["kind"], itemId: string, original: string) {
  const { enhancement } = useAiGlossary();
  return resolveReaderExplanation(enhancement, useContext(Identity), kind, itemId, original);
}

export function Evidence({ sources, documentId, notes, number = 1 }: { sources: EnhancementCitedSource[]; documentId: number; notes?: ReactNode; number?: number }) {
  const [page, setPage] = useState(0);
  const pages = Math.ceil(sources.length / 5);
  const current = Math.min(page, Math.max(0, pages - 1));
  return <SourcePopover number={number} onOpen={() => setPage(0)}>
    {notes}
    {pages > 1 && <nav aria-label="Source passages" className="mb-3 flex items-center justify-between gap-3">
      <ActionButton type="button" disabled={!current} onClick={() => setPage(current - 1)}>Prev</ActionButton>
      <span>Page {current + 1} of {pages}</span>
      <ActionButton type="button" disabled={current + 1 >= pages} onClick={() => setPage(current + 1)}>Next</ActionButton>
    </nav>}
    {sources.slice(current * 5, current * 5 + 5).map((source, index) => <div key={index} className="mb-4 last:mb-0">
      <blockquote className="whitespace-pre-wrap text-slate-700 dark:text-green-300">{source.quoted_text.replace(/\[\[QUOTED_BLOCK_(?:START|END)\]\]/g, '').trim()}</blockquote>
      <a className="underline" href={`/documents/${documentId}${source.start_char != null && source.end_char != null ? `?start=${source.start_char}&end=${source.end_char}` : ""}`}>Read bill text</a>
      {source.referenced_laws?.filter(law => law.url.startsWith("https://uscode.house.gov/us/usc/")).map(law =>
        <a className="mt-1 block text-sm underline" key={law.url + law.heading} href={law.url}>U.S. Code: {law.heading}</a>)}
    </div>)}
  </SourcePopover>;
}

export function ReaderExplanation({ kind, itemId, original, fallback = original, citation, heading, details, renderCitation, hideHeading, citationNumber }: {
  kind: ReaderExplanationItem["kind"]; itemId: string; original: string; fallback?: string; citation?: ReactNode; heading?: string; details?: ReactNode;
  renderCitation?: (notes: ReactNode) => ReactNode;
  hideHeading?: boolean;
  citationNumber?: number;
}) {
  const item = useReaderExplanation(kind, itemId, original);
  if (heading) {
    const paragraphs = explanationParagraphs(item?.text ?? fallback);
    const source = item ? <Evidence sources={item.cited_sources} documentId={item.document_id} notes={details} number={citationNumber} /> : renderCitation?.(details) ?? citation;
    return <>
      {!hideHeading && <h4 className="mb-2 text-lg font-semibold text-slate-950 dark:text-green-200">{heading}</h4>}
      <ReaderText text={paragraphs.join(" ")} citation={source} />
    </>;
  }
  if (!item) return <p className="leading-7 text-slate-900 dark:text-green-100">{fallback}{citation}</p>;
  return <div>
    <p className="leading-7 text-slate-900 dark:text-green-100">{item.text}<Evidence sources={item.cited_sources} documentId={item.document_id} notes={details} number={citationNumber} /></p>
  </div>;
}

function SummaryParagraphs({ paragraphs }: { paragraphs: { text: string }[] }) {
  return <div className="mt-2 space-y-3">{paragraphs.map(({ text }, index) =>
    <p key={index} className="w-full text-base leading-7 text-slate-900 dark:text-green-100">{text}</p>)}</div>;
}

export function ReaderSummary({ children }: { children: ReactNode }) {
  const { enhancement } = useAiGlossary();
  const identity = useContext(Identity);
  const legacy = useLegacyReader();
  const result = compatibleReader(enhancement, identity);
  if (legacy?.overview.length && identity?.documentId != null) return <SummaryParagraphs paragraphs={legacy.overview} />;
  if (!result?.summary.length || result.summary.some(item => !item.cited_sources.length)) {
    if (result?.claim_contract !== "claims-1") return <>{children}</>;
    return <>
      <p className="mb-2 text-sm font-semibold text-slate-600">Original summary</p>
      {children}
    </>;
  }
  return <SummaryParagraphs paragraphs={result.summary} />;
}

function useLegacyReader() {
  const { enhancement } = useAiGlossary();
  const result = enhancement?.result;
  return result && result.schema_version !== "1.4" ? result : null;
}

/** Older reports are displayed as their own saved version, never guessed onto NLP IDs. */
export function LegacyReaderChanges({ children }: { children: ReactNode }) {
  const result = useLegacyReader();
  const { enhancement } = useAiGlossary();
  const identity = useContext(Identity);
  const [page, setPage] = useState(1);
  const reader = useCompatibleReader();
  if (reader?.source_review?.policy_changes?.length) return <PolicyChanges key={`${enhancement?.id}-${reader.identity.contract_hash}`} reader={reader} />;
  if (reader?.source_review) return <>{children}<ReviewedChanges key={`${reader.identity.contract_hash}-${enhancement?.id}`} reader={reader} /></>;
  if (!result || identity?.documentId == null) return <>{children}</>;
  const rows = [
    ...result.key_impacts.map(item => ({ ...item, label: "Change" })),
    ...result.obligations.map(item => ({ text: item.funding_text ?? `${item.actor} ${{ required: "must", prohibited: "must not", permitted: "may", unspecified: "" }[item.modality]} ${item.action}${item.conditions ? ` ${item.conditions}` : ""}`, cited_sources: item.cited_sources, label: "Requirement" })),
    ...result.funding_and_timing.map(item => ({ ...item, label: item.kind === "funding" ? "Money" : "Timing" })),
    ...result.uncertain_language.map(item => ({ ...item, text: `${item.text} ${item.why_it_matters}`, label: "Uncertainty" })),
  ];
  const totalPages = Math.max(1, Math.ceil(rows.length / 6));
  const current = Math.min(page, totalPages);
  return <div>
    {enhancement?.coverage_notice && <p className="mb-3 text-sm text-amber-800 dark:text-amber-300">{enhancement.coverage_notice}</p>}
    <StableResults page={current} label="Enhanced explanations"><ul>{rows.slice((current - 1) * 6, current * 6).map((item, index) => {
      const paragraphs = explanationParagraphs(item.text);
      return <li key={`${current}-${index}`} className="border-b border-slate-200 py-5 last:border-b-0 dark:border-green-900/70">
        {paragraphs.map((text, index) => <p key={index} className="mt-2 w-full leading-7">{text}{index === paragraphs.length - 1 && <Evidence sources={item.cited_sources} documentId={identity.documentId!} />}</p>)}
      </li>;
    })}</ul></StableResults>
    {totalPages > 1 && <nav aria-label="AI explanation pages" className="mt-4 flex items-center justify-center gap-4">
      <ActionButton type="button" disabled={current === 1} onClick={() => setPage(current - 1)} className="rounded border px-3 py-2 disabled:opacity-40">Prev</ActionButton>
      <span>Page {current} of {totalPages}</span>
      <ActionButton type="button" disabled={current === totalPages} onClick={() => setPage(current + 1)} className="rounded border px-3 py-2 disabled:opacity-40">Next</ActionButton>
    </nav>}
  </div>;
}

const UNVERIFIED_REFERENCE_PLACEHOLDER =
  "This rule refers to another provision. Its full meaning has not been verified yet.";

function PolicyChanges({ reader }: { reader: NonNullable<ReturnType<typeof useCompatibleReader>> }) {
  const [page, setPage] = useState(0);
  const allRows = reader.source_review?.policy_changes ?? [];
  const rows = allRows.filter((item) => item.text !== UNVERIFIED_REFERENCE_PLACEHOLDER);
  const unverifiedRows = allRows.filter((item) => item.text === UNVERIFIED_REFERENCE_PLACEHOLDER);
  const pageCount = Math.max(1, Math.ceil(rows.length / 6));
  const current = Math.min(page, pageCount - 1);

  return <div>
    {/* Overlaid grid pages reserve the tallest page's natural height at every
        viewport width. Inactive pages cannot be read, clicked or tabbed into. */}
    <div className="grid">
      {Array.from({ length: pageCount }, (_, index) => {
        const pageRows = rows.slice(index * 6, index * 6 + 6);
        return <ul key={index}
          aria-label="Bill policy changes" aria-hidden={index !== current} inert={index !== current}
          style={{ gridArea: '1 / 1', visibility: index === current ? 'visible' : 'hidden' }}
          className="m-0 min-w-0 self-start list-none space-y-7">
          {pageRows.map((item, offset) => (
            <li key={offset}>
              <h4 className="mb-1 text-base font-semibold text-slate-950 dark:text-green-200">{item.title}</h4>
              <p className="w-full leading-7 text-slate-800 dark:text-green-100">{item.text}<Evidence number={index * 6 + offset + 1} sources={item.cited_sources} documentId={reader.identity.document_id} /></p>
            </li>
          ))}
        </ul>;
      })}
    </div>
    {pageCount > 1 && <nav aria-label="Policy explanation pages" className="mt-6 flex items-center justify-center gap-4">
      <ActionButton type="button" disabled={current === 0} onClick={() => setPage(current - 1)} className="rounded border px-3 py-2 disabled:opacity-40">Prev</ActionButton>
      <span aria-live="polite" className="min-w-24 text-center tabular-nums">Page {current + 1} of {pageCount}</span>
      <ActionButton type="button" disabled={current === pageCount - 1} onClick={() => setPage(current + 1)} className="rounded border px-3 py-2 disabled:opacity-40">Next</ActionButton>
    </nav>}
    {unverifiedRows.length > 0 && (
      <details className="mt-6 border-t border-slate-200 pt-3 text-sm text-slate-600 dark:border-green-900/60 dark:text-green-500">
        <summary className="cursor-pointer font-medium">
          {unverifiedRows.length} cross-referenced {unverifiedRows.length === 1 ? "provision" : "provisions"} not yet verified
        </summary>
        <ul className="mt-3 list-none space-y-3">
          {unverifiedRows.map((item, offset) => (
            <li key={offset}>
              <span className="font-semibold text-slate-800 dark:text-green-300">{item.title}</span>
              <Evidence number={rows.length + offset + 1} sources={item.cited_sources} documentId={reader.identity.document_id} />
            </li>
          ))}
        </ul>
      </details>
    )}
  </div>;
}

function ReviewedChanges({ reader }: { reader: NonNullable<ReturnType<typeof useCompatibleReader>> }) {
  const [page, setPage] = useState(1);
  const rows = [...(reader.source_review?.additional_changes ?? [])]
    .sort((a, b) => (a.cited_sources[0]?.start_char ?? 0) - (b.cited_sources[0]?.start_char ?? 0));
  const pages = Math.max(1, Math.ceil(rows.length / 6));
  if (!rows.length) return null;
  return <div className="mt-6"><h4 className="mb-4 text-lg font-semibold">Other changes</h4><StableResults page={page} label="Additional changes"><ul className="space-y-5">{rows.slice((page - 1) * 6, page * 6).map((item, index) =>
    <li key={`${page}-${index}`} className="leading-7">{item.text}<Evidence number={(page - 1) * 6 + index + 1} sources={item.cited_sources} documentId={reader.identity.document_id} /></li>)}</ul></StableResults>
    {pages > 1 && <nav aria-label="Additional provision pages" className="mt-5 flex items-center justify-center gap-4">
      <ActionButton disabled={page === 1} onClick={() => setPage(page - 1)} className="rounded border px-3 py-2 disabled:opacity-40">Prev</ActionButton>
      <span>Page {page} of {pages}</span><ActionButton disabled={page === pages} onClick={() => setPage(page + 1)} className="rounded border px-3 py-2 disabled:opacity-40">Next</ActionButton>
    </nav>}</div>;
}
