import {test, expect} from '@playwright/test';
import fixture from './fixtures/reader-simulated.json';
import { readFileSync } from 'node:fs';

const replayFile = process.env.E2E_CLAIM_REPLAY;
for (const partial of (replayFile ? [true] : [false,true])) test(`${replayFile ? "recorded provider" : "simulated"} ${partial ? "partial" : "complete"} reader renders source-backed explanations without model calls`, async ({page}, info) => {
  const replay = replayFile ? JSON.parse(readFileSync(replayFile, 'utf8')).result : null;
  const identity = replay?.identity ?? fixture.source_manifest;
  const result = replay ?? {...fixture.result, identity,
    ...(partial ? {claim_contract:"claims-1", summary:[], coverage_gaps:[{possible_money:true,cited_sources:[{
      quoted_text:"Unresolved payment rule",start_char:15,end_char:38,
    }]}], source_review:{...fixture.result.source_review,financial_items:[]}} : {})};
  const simulated = {...fixture, result, source_manifest:{...fixture.source_manifest,...identity}};
  let mutations = 0;
  page.on('request', r => { if(r.method() === 'POST' && r.url().includes('/enhancements/')) mutations++; });
  await page.route('**/api/**', async route => {
    if (!['GET', 'HEAD', 'OPTIONS'].includes(route.request().method()))
      return route.fulfill({status:403,json:{detail:'Read-only simulated test'}});
    return route.fallback();
  });
  await page.route('**/api/auth/session/current/', r => r.fulfill({json:{authenticated:true,user:{email:'simulation@example.test'}}}));
  await page.route('**/api/capabilities/', r => r.fulfill({json:{llm_enhancements:true}}));
  await page.route(url => url.pathname === '/api/tracking/', r => r.fulfill({json:{bills:[],topics:[],legislators:[],is_staff:false}}));
  await page.route('**/enhancements/latest/', r => r.fulfill({json:{...simulated,active_reader:simulated}}));
  await page.route('**/enhancements/', r => r.fulfill({json:{count:0,results:[]}}));
  await page.route(url => url.pathname === '/api/bills/460/', r => r.fulfill({json:{
    id:460, bill_number:'H.R. 460', session:119, title:'Simulated reader bill', jurisdiction:'federal',
    status:'introduced', documents:[], topics:[], summary_preview:'', latest_contract:{
      id:identity.contract_id, contract_hash:identity.contract_hash,
      document:identity.document_id, document_version_label:'Introduced',
      computed_at:'2026-01-01', schema_version:'2.1-legal-nlp', coverage_note:'Simulated bill text',
      orientation:{purpose_clause:null,purpose_line_item_id:null},
      reader_stats:{line_item_count:0,financial_item_count:0,timeline_item_count:0,definition_item_count:0,section_group_count:0}
    },
    sponsor:null, sponsor_name:null, introduced_at:null, last_action_at:null, summary_has_more:false,
    summary_source:null, summary_version_code:null, summary_action_date:null, summary_last_updated_at:null,
    processing_status:'complete', source_api_id:null, congress_gov_url:null,
    created_at:'2026-01-01', updated_at:'2026-01-01'
  }}));
  await page.goto('/bills/460?tab=changes');
  if (partial) {
    if (result.summary.length) {
      await expect(page.getByText(result.summary[0].text,{exact:false}).first()).toBeVisible();
    } else await expect(page.getByText('Original summary',{exact:true})).toBeVisible();
    const gap = page.getByText(/Partial enhancement · See bill text/);
    await expect(gap).toHaveCount(0);
    await expect(page.getByRole('heading',{name:result.source_review.policy_changes[0].title,exact:true}).first()).toBeVisible();
    await page.getByRole('tab',{name:'Money',exact:true}).click();
    if (result.source_review.financial_items.length) {
      const text = result.source_review.financial_items[0].text;
      const displayed = page.getByRole('tabpanel', {name:'Money'}).getByText(text,{exact:false}).first();
      await expect(displayed).toBeVisible();
      await page.screenshot({path:info.outputPath('recorded-money-desktop.png')});
      await page.setViewportSize({width:390,height:844});
      await expect(displayed).toBeVisible();
      expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true);
      await page.screenshot({path:info.outputPath('recorded-money-mobile.png')});
    } else {
      await expect(page.getByText('No financial provisions verified yet.')).toBeVisible();
      await expect(page.getByRole('link',{name:'Read unchecked passage'})).toHaveAttribute('href',`/documents/${identity.document_id}?start=15&end=38`);
    }
    await page.getByRole('button',{name:'Original',exact:true}).click();
    await expect(gap).toHaveCount(0);
    expect(mutations).toBe(0);
    return;
  }
  await expect(page.getByText(fixture.result.summary[0].text,{exact:false})).toBeVisible();
  for(const p of fixture.result.source_review.policy_changes) {
    await expect(page.getByRole('heading',{name:p.title,exact:true})).toBeVisible();
    await expect(page.getByText(p.text,{exact:false})).toBeVisible();
  }
  await expect(page.getByRole('list', {name:'Bill policy changes'}).locator('p').filter({hasText:/^\.\[/})).toHaveCount(0);
  await expect(page.getByText('.',{exact:true})).toHaveCount(0);
  const summary = page.locator('section').filter({has:page.getByRole('heading',{name:'Summary',exact:true})}).last();
  await expect(summary.getByRole('button',{name:/^Source \d+$/})).toHaveCount(0);
  await page.getByRole('list',{name:'Bill policy changes'}).getByRole('button',{name:'Source 1',exact:true}).click();
  await expect(page.getByRole('link',{name:'Read bill text',exact:true})).toBeVisible();
  await page.keyboard.press('Escape');
  await page.screenshot({path:info.outputPath('SIMULATED-reader-desktop.png'),fullPage:true});
  await page.getByRole('tab',{name:'Money',exact:true}).click();
  await expect(page.getByText(fixture.result.source_review.financial_items[0].text,{exact:false})).toBeVisible();
  await page.getByRole('tab',{name:'What this bill does',exact:true}).click();
  await page.setViewportSize({width:390,height:844});
  await expect(page.getByText(fixture.result.summary[0].text,{exact:false})).toBeVisible();
  expect(await page.evaluate(()=>document.documentElement.scrollWidth <= innerWidth)).toBe(true);
  await page.screenshot({path:info.outputPath('SIMULATED-reader-mobile.png'),fullPage:true});
  expect(mutations).toBe(0);
});
