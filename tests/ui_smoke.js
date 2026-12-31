/* Full inline script smoke test with a minimal fake DOM. Not a visual browser test. */
const fs=require('fs'),vm=require('vm'),assert=require('assert');
const html=fs.readFileSync('index.html','utf8');
const body=html.match(/<script>([\s\S]*?)<\/script>/g).at(-1).slice(8,-9);
const input=JSON.parse(fs.readFileSync(0,'utf8')),elements={};
const stub=()=>({innerHTML:'',textContent:'',value:'',dataset:{},style:{},scrollTop:0,clientWidth:500,
  classList:{add(){},remove(){},toggle(){},contains(){return false}},setAttribute(){},addEventListener(){},
  querySelector(){return stub()},scrollIntoView(){},appendChild(){},remove(){}});
const document={getElementById(id){return elements[id]??=stub()},querySelectorAll(){return []},addEventListener(){},body:stub(),createElement:stub};
const window={STOCK_DATA:input};
const ctx=vm.createContext({document,window,location:{protocol:'file:'},localStorage:{getItem(){return null},setItem(){},removeItem(){}},
 matchMedia:()=>({matches:true}),performance:{now:()=>0},requestAnimationFrame(){},ResizeObserver:class{observe(){}},
 Date,URL,Blob:class{},CSS:{escape:x=>x},console,setTimeout(){},clearTimeout(){},scrollTo(){}});
vm.runInContext(body.replace(/}\s*$/,`
state.view='long';render();
if(window.STOCK_DATA.expectLong) {if(!document.getElementById('list').innerHTML.includes('ถึงโซนเฝ้าดูถือยาว')) throw Error('long-term candidate card missing');}
state.view='all';render();openDetail(DATA.stocks[0].s);rulesForm();renderBacktest();
}`),ctx);
assert(elements.list.innerHTML.includes(input.stocks[0].s),'stock card missing');
assert(elements.dBody.innerHTML.includes('คุณภาพระยะยาว'),'score detail missing');
assert(elements.btBody.innerHTML.includes('Forward test')||elements.btBody.textContent.includes('OHLC'),'backtest view missing');
assert(elements.ruleSync.textContent.includes('ตรงกับ')||elements.ruleSync.textContent.includes('ต่างจาก')||elements.ruleSync.textContent.includes('ไม่ทราบ'),'rules sync missing');
console.log('DOM-stub smoke passed');
