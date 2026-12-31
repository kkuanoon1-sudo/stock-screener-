// Evaluate a phase's own browser screening code on real stocks.json data, no DOM.
const fs=require('fs'),vm=require('vm');
const [html,dataPath,nowArg]=process.argv.slice(2);
const src=fs.readFileSync(html,'utf8');
const exAt=src.indexOf('function expandDays(');const ex=exAt<0?'':src.slice(exAt,src.indexOf('\n',exAt));
const code=src.slice(src.indexOf('const DEF='),src.indexOf('const PRESETS='))+
  src.slice(src.indexOf('function rsiS('),src.indexOf('function regionOf('))+'\n'+ex;
const D=JSON.parse(fs.readFileSync(dataPath,'utf8'));
const now=+nowArg||Date.now()/1000;
const ctx=vm.createContext({DATA:D,D,now,console});
vm.runInContext(code,ctx);
const out=vm.runInContext(`(()=>{const R=typeof normalizeRules==='function'?normalizeRules(D.alertRules||{}):{...DEF};
 return D.stocks.map(s=>{let e;try{if(typeof expandDays==='function')expandDays(s);e=evalS(s,R,now)}catch(err){return {s:s.s,err:String(err)}}
  const L=e.L||[];return {s:s.s,st:e.st,fund:!!e.fund,ready:e.ready===undefined?!!(e.fund&&e.st==='turn'):!!e.ready,
   pass:e.pass,app:e.app,unknown:L.filter(c=>c.pass==null).map(c=>c.lab),failed:L.filter(c=>c.pass===false).map(c=>c.lab),
   lv:e.lv,rr:e.rr??null,quality:e.quality??null,pFresh:e.pFresh??null,fFresh:e.fFresh??null,
   score:e.intelligence&&e.intelligence.score!=null?e.intelligence.score:null}})})()`,ctx);
console.log(JSON.stringify(out));
