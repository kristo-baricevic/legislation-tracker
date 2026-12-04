import { render, screen } from '@testing-library/react';
import userEvent from '@testing-library/user-event';
import { expect, it } from 'vitest';
import { ReviewedMoney } from '@/app/bills/[id]/reviewed-money';
import type { ReaderEnhancementResult } from '@/lib/api';

it('renders discovered amounts independently of NLP and filters and paginates them', async () => {
  const result: ReaderEnhancementResult = { schema_version: '1.4', identity: { contract_id: 1, contract_hash: 'hash', document_id: 19587, document_content_hash: 'text' }, summary: [], explanations: [],
    source_review: { reviewed_sources: ['src_0001'], additional_changes: [], financial_items: Array.from({ length: 11 }, (_, i) => ({ label: i === 10 ? 'Housing grants' : 'Tax credit', amount_display: i === 10 ? '$100–200 million' : '$85 per ton', text: `Provision ${i}`, fiscal_years: [i === 10 ? 2028 : 2027], cited_sources: [{ source_ref: 'src_0001', label: 'Cited source', section_label: 'Sec. 107', quoted_text: 'shall be not less than $100,000,000', start_char: 20, end_char: 58 }] })) } };
  const { rerender } = render(<ReviewedMoney result={result} />);
  expect(screen.getAllByText('$85 per ton')).toHaveLength(10);
  expect(screen.getAllByRole('columnheader', {name:'Description'})).toHaveLength(1);
  expect(screen.queryByText('Amount not extracted')).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Next' }));
  expect(screen.getByText('$100–200 million')).toBeVisible();
  await userEvent.selectOptions(screen.getByLabelText('Financial action'), 'Housing grants');
  expect(screen.getByText('Provision 10')).toBeVisible();
  expect(screen.queryByRole('navigation', { name: 'Financial provision pages' })).not.toBeInTheDocument();
  await userEvent.click(screen.getByRole('button', { name: 'Source 1' }));
  expect(screen.getByRole('link', { name: 'Read bill text' })).toHaveAttribute('href', '/documents/19587?start=20&end=58');
  await userEvent.selectOptions(screen.getByLabelText('Fiscal year'), '2027');
  expect(screen.getByText('No financial provisions match these filters.')).toBeVisible();
  rerender(<ReviewedMoney result={{ ...result, source_review: { ...result.source_review!, financial_items: [] } }} />);
  expect(screen.getByText('No financial provisions were found in this bill.')).toBeVisible();
});

it('uses a column header, not the policy title, and cites duplicate passages once (15778)', async () => {
  const heading = { source_ref:'s', label:'Cited source' as const, section_label:null, quoted_text:'Grants for maternal health',start_char:20,end_char:46 };
  const clause = {...heading, quoted_text:'Authorization of appropriations',start_char:100,end_char:131};
  const grant = {label:'Authorization',amount_display:'$15,000,000',text:'Congress may provide $15 million each year.',fiscal_years:[],cited_sources:[clause,heading]};
  const result: ReaderEnhancementResult = {schema_version:'1.4',identity:{contract_id:null,contract_hash:null,document_id:42,document_content_hash:'hash'},summary:[],explanations:[],
    coverage_gaps:[{possible_money:true,cited_sources:[heading,clause]}],
    source_review:{financial_items:[grant],reviewed_sources:['s'],additional_changes:[],policy_changes:[{title:'Grant funding authority',text:grant.text,cited_sources:[heading,clause]}]}};
  const {rerender} = render(<ReviewedMoney result={result}/>);
  expect(screen.getByRole('columnheader',{name:'Description'})).toBeVisible();
  expect(screen.queryByText('Grant funding authority')).not.toBeInTheDocument();
  expect(screen.getAllByRole('button',{name:/Source /})).toHaveLength(1);
  expect(screen.queryByText(/Unverified money provisions/)).not.toBeInTheDocument();
  expect(screen.queryByRole('link',{name:/unchecked passage/i})).not.toBeInTheDocument();
  expect(screen.getByRole('region',{name:'Enhanced financial provisions'})).not.toHaveClass('stable-results');
  const elsewhere = {...clause,start_char:400,end_char:431};
  rerender(<ReviewedMoney result={{...result,coverage_gaps:[{possible_money:true,cited_sources:[elsewhere,heading]}]}}/>);
  expect(screen.getByRole('link',{name:/unchecked passage/i})).toHaveAttribute('href','/documents/42?start=400&end=431');
});
