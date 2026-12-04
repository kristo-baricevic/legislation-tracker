const {chromium} = require(require.resolve('@playwright/test',{paths:[process.cwd()]}));
const assert=require('node:assert/strict');
// Run from legislation-tracker-client against the populated local stack. No paid calls.
const sources=require('./bill1474-document1892.json');
const hash = text => require('node:crypto').createHash('sha256').update(text.trim()).digest('hex');
const structure=new Set(['src_0038:p0001.1','src_0040:p0001.3','src_0040:p0001.4','src_0040:p0005.2','src_0040:p0006.4','src_0040:p0006.5','src_0040:p0011.3']);
(async()=>{
 const b=await chromium.launch();try {
 const p=await b.newPage();
 await p.goto('http://localhost:13000/bills/1474?tab=changes');
 const list=p.getByRole('list',{name:'Bill policy changes'}); await list.waitFor();
 const summary=p.getByRole('heading',{name:'Summary',exact:true}).locator('..');
 const enhanced=await summary.locator('p').allTextContents();assert(enhanced.length);
 assert.equal(await summary.getByRole('button',{name:/Source \d/}).count(),0);
 const covered=new Set(), titles=[], missing=[];
 let pages=0;
 do{
  pages++;
  for(const row of await list.getByRole('listitem').all()){
   const title=await row.locator('h4').innerText();titles.push(title);
   const button=row.getByRole('button',{name:/Source \d/}); await button.click();
   const dlg=p.getByRole('dialog');await dlg.waitFor();
   do{
    const qs=await dlg.locator('blockquote').allTextContents();
    assert(qs.length>0,title);
    for(const q of qs) for(const [key,v] of Object.entries(sources)) if(v===hash(q))covered.add(key);
    const n=dlg.getByRole('button',{name:'Next'});if(!await n.count()||await n.isDisabled())break;
    await n.click();
   }while(true);
   await dlg.getByRole('button',{name:'Close source'}).click();
  }
  const next=p.getByRole('navigation',{name:'Policy explanation pages'}).getByRole('button',{name:'Next'});
  if(await next.isDisabled())break;await next.click();
 }while(pages<20);
 for(const k of Object.keys(sources))if(!structure.has(k)&&!covered.has(k))missing.push(k);
 await p.getByRole('button',{name:'Original',exact:true}).click();
 const original=await summary.locator('p').allTextContents();assert.notDeepEqual(original,enhanced);
 console.log(JSON.stringify({pages,rows:titles.length,enhanced,covered:covered.size,missing,titles},null,2));
 assert.deepEqual(missing,[]);assert.equal(new Set(titles).size,titles.length);
 }finally{await b.close()}
})().catch(e=>{console.error(e);process.exitCode=1;});
