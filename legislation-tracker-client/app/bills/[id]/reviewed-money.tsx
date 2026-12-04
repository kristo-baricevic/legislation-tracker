"use client";

import ActionButton from "@/app/components/ActionButton";
import { Dropdown } from "@/app/components/FilterControls";
import { useState } from 'react';
import { StableResults } from '@/app/components/StableResults';
import type { EnhancementCitedSource, ReaderEnhancementResult } from '@/lib/api';
import { Evidence } from './reader-explanation';
import { MoneyTable } from './money-table';

function passageKey(s: EnhancementCitedSource) {
  return JSON.stringify([s.source_ref, s.start_char, s.end_char, s.quoted_text]);
}

export function ReviewedMoney({ result }: { result: ReaderEnhancementResult }) {
  const [action, setAction] = useState('');
  const [year, setYear] = useState('');
  const [page, setPage] = useState(1);
  const all = result.source_review?.financial_items ?? [];
  const moneyGaps = result.coverage_gaps?.filter(gap => gap.possible_money) ?? [];
  const shownSources = new Set(all.flatMap(item => item.cited_sources.map(passageKey)));
  const unchecked = new Map(moneyGaps.flatMap(gap => gap.cited_sources)
    .filter(s => s.start_char != null && s.end_char != null && s.end_char > s.start_char && !shownSources.has(passageKey(s)))
    .map(s => [passageKey(s), s] as const));
  const passage = unchecked.values().next().value;
  const rows = all.filter(item => (!action || item.label === action) && (!year || item.fiscal_years.includes(Number(year))));
  const pages = Math.max(1, Math.ceil(rows.length / 10));
  const current = Math.min(page, pages);
  const years = [...new Set(all.flatMap(item => item.fiscal_years))].sort();
  const actions = [...new Set(all.map(item => item.label))].sort();
  return <section className="mb-6 overflow-hidden rounded-lg border border-slate-300 bg-white shadow-sm">
    <header className="flex flex-wrap items-baseline justify-between gap-2 border-b border-slate-200 bg-slate-50 p-4">
      <h2 className="text-xl font-semibold">Money in this bill</h2>
      {passage && <a className="text-sm underline" href={`/documents/${result.identity.document_id}?start=${passage.start_char}&end=${passage.end_char}`}>{unchecked.size > 1 ? "Read first unchecked passage" : "Read unchecked passage"}</a>}
    </header>
    <div className="p-4">
      {(actions.length > 1 || years.length > 0) && <div className="mb-4 flex flex-wrap gap-3">
        {actions.length > 1 && <label className="text-sm font-semibold">Financial action<Dropdown className="ml-2 rounded border border-slate-300 bg-white px-3 py-2" value={action} onChange={e => { setAction(e.target.value); setPage(1); }}>
          <option value="">All actions</option>{actions.map(label => <option key={label}>{label}</option>)}
        </Dropdown></label>}
        {years.length > 0 && <label className="text-sm font-semibold">Fiscal year<Dropdown className="ml-2 rounded border border-slate-300 bg-white px-3 py-2" value={year} onChange={e => { setYear(e.target.value); setPage(1); }}>
          <option value="">All years</option>{years.map(value => <option key={value}>{value}</option>)}
        </Dropdown></label>}
      </div>}
      <StableResults page={`${action}:${year}:${current}`} label="Enhanced financial provisions" reserveHeight={all.length > 10}>
      {!rows.length && <p>{all.length ? "No financial provisions match these filters."
        : result.coverage_gaps?.length ? "No financial provisions verified yet." : "No financial provisions were found in this bill."}</p>}
      {rows.length > 0 && <MoneyTable>{rows.slice((current - 1) * 10, current * 10).map((item, index) => <tr key={`${current}-${index}`}>
        <td><span className="text-sm font-semibold text-slate-600">{item.label}</span><p className="mt-2 font-semibold">{item.amount_display}</p></td>
        <td><p className="leading-7">{item.text}{item.cited_sources.length > 0 && <Evidence number={(current - 1) * 10 + index + 1} sources={item.cited_sources} documentId={result.identity.document_id} />}</p></td>
      </tr>)}</MoneyTable>}
      </StableResults>
      {pages > 1 && <nav aria-label="Financial provision pages" className="mt-5 flex items-center justify-center gap-4">
        <ActionButton disabled={current === 1} onClick={() => setPage(current - 1)} className="rounded border px-3 py-2 disabled:opacity-40">Prev</ActionButton>
        <span>Page {current} of {pages}</span><ActionButton disabled={current === pages} onClick={() => setPage(current + 1)} className="rounded border px-3 py-2 disabled:opacity-40">Next</ActionButton>
      </nav>}
    </div>
  </section>;
}
