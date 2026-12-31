// Evaluate the actual browser screening functions, without requiring a DOM.
const fs=require('fs'),vm=require('vm');
const html=fs.readFileSync('index.html','utf8');
const source=html.slice(html.indexOf('const DEF='),html.indexOf('const PRESETS='))+
  html.slice(html.indexOf('function rsiS('),html.indexOf('function regionOf('));
const input=JSON.parse(fs.readFileSync(0,'utf8'));
const ctx=vm.createContext({DATA:{fx:input.fx||{USD:1}},input});
vm.runInContext(source,ctx);
const out=vm.runInContext(`input.stocks.map(s=>{const R=normalizeRules(input.rules), e=evalS(s,R,input.now);return {
  st:e.st,lv:e.lv,rr:e.rr,atr:e.t.atr,rsi:e.t.rsi,fund:e.fund,ready:e.ready,unknown:e.unknown,longTerm:e.longTerm,
  ...(typeof e.intelligence==='object'?{intelligence:e.intelligence}:{}),hist:histCheck(s)
}})`,ctx);
console.log(JSON.stringify(out));
