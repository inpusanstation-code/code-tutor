/* 래더 시뮬레이터 — 니모닉(IL)을 실제 PLC처럼 스캔 단위로 실행한다 (PLC 없이 동작 실험용).
   - 접점/코일/SET/RST/PLS/PLF/FF, 타이머(100ms 단위), 카운터, 비교 접점, MOV·INC·DEC·사칙연산, ANB/ORB/MPS/MRD/MPP, INV/MEP/MEF
   - 결과는 PLC 모니터와 같은 형식 {X0:1, T0:0, 'T0.v':12, D0:5} 이라 래더 그림에 그대로 칠할 수 있다. */
(function(root){
const LOAD=/^LD(I|P|F|PI|FI)?$/, AND=/^AN(I|D|DP|DF|DPI|DFI)$/, OR=/^OR(I|P|F|PI|FI)?$/;
const CMP=/^(LD|AND|OR)(D|E|\$)?(=|<>|<=|>=|<|>)$/;
const STACK=new Set(['ANB','ORB','MPS','MRD','MPP']), SPECIAL=new Set(['INV','MEP','MEF']), STANDALONE=new Set(['END','FEND','NOP']);
const DEV=/^(SB|SW|SM|SD|ZR|[XYBWMLFVSDRTCZ])([0-9A-F]+)$/;
const WORD=new Set(['D','W','R','ZR','SD','Z','SW']);
const ARITH={ADD:'+',SUB:'-',MUL:'*',DIV:'/','+':'+','-':'-','*':'*','/':'/'};
const SUPPORTED_OUT=new Set(['OUT','SET','RST','PLS','PLF','FF','MOV','INC','DEC','ADD','SUB','MUL','DIV','+','-','*','/','BCD','BIN','ZRST','FMOV','BMOV','CMP']);

function kind(ins){
  const m=ins.match(CMP);
  if(LOAD.test(ins)||(m&&m[1]==='LD')) return 'load';
  if(ins==='AND'||AND.test(ins)||(m&&m[1]==='AND')) return 'and';
  if(OR.test(ins)||(m&&m[1]==='OR')) return 'or';
  if(STACK.has(ins)) return ins.toLowerCase();
  if(SPECIAL.has(ins)) return 'special';
  if(STANDALONE.has(ins)) return 'standalone';
  return 'output';
}
// MOVP → {base:'MOV', pulse:true}, DMOVP → {base:'MOV', dbl:true, pulse:true}
function opName(ins){
  let s=ins, pulse=false, dbl=false;
  if(!SUPPORTED_OUT.has(s)&&s.length>1&&s.endsWith('P')&&!['PLS','PLF'].includes(s)){pulse=true;s=s.slice(0,-1)}
  if(!SUPPORTED_OUT.has(s)&&s.length>1&&s.startsWith('D')&&!/^D\d/.test(s)){dbl=true;s=s.slice(1)}
  return {base:s,pulse,dbl};
}
function parse(text){
  const out=[];
  String(text||'').split('\n').forEach((raw,i)=>{
    const s=raw.trim(); if(!s||s.startsWith('//')) return;
    const body=s.split(';')[0], note=s.includes(';')?s.slice(s.indexOf(';')+1).trim():'';
    const t=body.split(/\s+/).filter(Boolean); if(!t.length) return;
    const ins=t[0].toUpperCase();
    out.push({line:i+1,ins,ops:t.slice(1).map(x=>x.toUpperCase()),note,kind:kind(ins)});
  });
  return out;
}
const devHead=d=>{const m=String(d).match(DEV);return m?m[1]:null};
const wrap16=v=>((Math.trunc(v)+32768)&65535)-32768;
const wrap32=v=>Math.trunc(v)|0;

class LadderSim{
  constructor(){this.prog=[];this.devs=[];this.notes={};this.timerUnit=100;this.reset()}
  reset(){
    this.bits={};this.words={};this.tc={};this.prev={};this.forced={};
    this.time=0;this.scans=0;this.log=[];this.logN=0;this.unsupported=new Set();this.last=null;this.stopAt=null;
    this.devs.forEach(d=>this._ensure(d));
  }
  _ensure(d){const h=devHead(d); if(h==='T'||h==='C'){this.tc[d]??={v:0,on:0,ms:0}}}
  load(text){
    // 프로그램만 바꾸고 디바이스 상태는 유지 (편집하면서 실험할 수 있게)
    this.prog=parse(text); this.prev={}; this.unsupported=new Set();
    const seen=new Set(), written=new Set(); this.notes={};
    for(const r of this.prog){
      for(const o of r.ops) if(DEV.test(o)) seen.add(o);
      if(r.kind==='output'&&r.ops[0]) written.add(r.ops[0]);
    }
    // 디바이스 설명: 코일(출력) 노트를 접점 노트보다 우선
    for(const out of [true,false]) for(const r of this.prog)
      if((r.kind==='output')===out&&r.note&&r.ops[0]&&!this.notes[r.ops[0]]) this.notes[r.ops[0]]=r.note;
    this.devs=[...seen]; this.written=written; this.devs.forEach(d=>this._ensure(d));
    return this;
  }
  inputs(){return this.devs.filter(d=>devHead(d)==='X').sort((a,b)=>parseInt(a.slice(1),16)-parseInt(b.slice(1),16))}
  // 특수 릴레이: 프로그램이 직접 쓰지 않는 경우만 (Q: SM400… / FX: M8000…)
  _special(d){
    if(this.written&&this.written.has(d)) return null;
    const t=this.time, first=this.scans===0?1:0;
    switch(d){
      case 'SM400': case 'M8000': return 1;
      case 'SM401': case 'M8001': return 0;
      case 'SM402': case 'M8002': return first;
      case 'SM403': case 'M8003': return 1-first;
      case 'SM410': case 'M8012': return Math.floor(t/50)%2;
      case 'SM411': return Math.floor(t/100)%2;
      case 'SM412': case 'M8013': return Math.floor(t/500)%2;
      case 'SM413': return Math.floor(t/1000)%2;
      case 'M8014': return Math.floor(t/30000)%2;
    }
    return null;
  }
  bit(d){
    if(d in this.forced) return this.forced[d];
    const sp=this._special(d); if(sp!==null) return sp;
    const h=devHead(d);
    if(h==='T'||h==='C') return this.tc[d]?this.tc[d].on:0;
    if(WORD.has(h)) return (this.words[d]||0)?1:0;
    return this.bits[d]?1:0;
  }
  val(o){
    if(/^K-?\d+$/.test(o)) return parseInt(o.slice(1),10);
    if(/^H[0-9A-F]+$/.test(o)) return parseInt(o.slice(1),16);
    if(/^E-?[\d.]+(E[-+]?\d+)?$/.test(o)) return parseFloat(o.slice(1));
    const h=devHead(o);
    if(h==='T'||h==='C') return this.tc[o]?this.tc[o].v:0;
    if(h&&WORD.has(h)) return this.words[o]||0;
    if(h) return this.bit(o);
    return 0;
  }
  setWord(d,v,dbl){
    const h=devHead(d); if(!h) return;
    if(h==='T'||h==='C'){this._ensure(d);this.tc[d].v=Math.trunc(v);return}
    if(WORD.has(h)) this.words[d]=dbl?wrap32(v):wrap16(v); else this.bits[d]=v?1:0;
  }
  setInput(d,v){this.bits[d]=v?1:0}
  _rise(i,cur){const p=this.prev[i]||0;this.prev[i]=cur?1:0;return cur&&!p}
  _fall(i,cur){const p=this.prev[i]||0;this.prev[i]=cur?1:0;return !cur&&p}
  _contact(r,i){
    const m=r.ins.match(CMP);
    if(m){
      const a=this.val(r.ops[0]||''), b=this.val(r.ops[1]||'');
      return {'=':a===b,'<>':a!==b,'<=':a<=b,'>=':a>=b,'<':a<b,'>':a>b}[m[3]];
    }
    const cur=this.bit(r.ops[0]||''), s=r.ins.replace(/^(LD|AND|AN|OR)/,'');   // '', I, P, F, PI, FI (ANI → I)
    if(s==='P'||s==='DP') return this._rise(i,cur);
    if(s==='F'||s==='DF') return this._fall(i,cur);
    if(s==='PI'||s==='DPI') return !this._rise(i,cur);
    if(s==='FI'||s==='DFI') return !this._fall(i,cur);
    if(s==='I') return !cur;
    return !!cur;
  }
  _out(r,i,acc,dt){
    const {base,pulse,dbl}=opName(r.ins), o=r.ops, d=o[0];
    if(!SUPPORTED_OUT.has(base)){this.unsupported.add(r.ins);return}
    switch(base){
      case 'OUT':{
        const h=devHead(d);
        if(h==='T'){const t=this.tc[d]??={v:0,on:0,ms:0}, pre=this.val(o[1]||'K0');
          if(acc){t.ms+=dt;t.v=Math.min(pre,Math.floor(t.ms/this.timerUnit));t.on=t.v>=pre?1:0}else{t.ms=0;t.v=0;t.on=0}return}
        if(h==='C'){const c=this.tc[d]??={v:0,on:0,ms:0}, pre=this.val(o[1]||'K0');
          if(this._rise(i,acc)&&c.v<pre)c.v++; c.on=c.v>=pre?1:0;return}
        this.bits[d]=acc?1:0;return}
      case 'SET': if(acc) this.setWord(d,1); return;
      case 'RST':
        if(!acc) return;
        if(this.tc[d]){Object.assign(this.tc[d],{v:0,on:0,ms:0});return}
        this.setWord(d,0); return;
      case 'PLS': this.bits[d]=this._rise(i,acc)?1:0; return;
      case 'PLF': this.bits[d]=this._fall(i,acc)?1:0; return;
      case 'FF': if(this._rise(i,acc)) this.bits[d]=this.bits[d]?0:1; return;
    }
    const run=pulse?this._rise(i,acc):acc;
    if(!run) return;
    switch(base){
      case 'MOV': case 'BCD': case 'BIN': this.setWord(o[1],this.val(o[0]),dbl); return;
      case 'INC': this.setWord(d,this.val(d)+1,dbl); return;
      case 'DEC': this.setWord(d,this.val(d)-1,dbl); return;
      case 'ZRST': this._range(o[0],o[1],x=>this.tc[x]?Object.assign(this.tc[x],{v:0,on:0,ms:0}):this.setWord(x,0)); return;
      case 'FMOV': {const v=this.val(o[0]);this._block(o[1],this.val(o[2]||'K1'),x=>this.setWord(x,v));return}
      case 'BMOV': {const n=this.val(o[2]||'K1'),src=[];this._block(o[0],n,x=>src.push(this.val(x)));let k=0;this._block(o[1],n,x=>this.setWord(x,src[k++]));return}
      case 'CMP': return;   // 비교 결과 비트 3개 — 학습용으로는 생략
    }
    const op=ARITH[base];
    if(op){
      const [a,b,dst]=o.length>=3?[this.val(o[0]),this.val(o[1]),o[2]]:[this.val(o[1]),this.val(o[0]),o[1]];
      let v=op==='+'?a+b:op==='-'?a-b:op==='*'?a*b:(b===0?a:Math.trunc(a/b));
      this.setWord(dst,v,dbl);
    }
  }
  _block(start,n,fn){const h=devHead(start); if(!h) return; const num=parseInt(start.slice(h.length),10); for(let k=0;k<n&&k<4096;k++)fn(h+(num+k))}
  _range(a,b,fn){const h=devHead(a); if(!h||devHead(b)!==h) return; const x=parseInt(a.slice(h.length),10), y=parseInt(b.slice(h.length),10); for(let k=x;k<=y&&k-x<4096;k++)fn(h+k)}
  scan(dt){
    dt=dt??this.timerUnit;
    let acc=false, blk=[], mps=[], prevKind=null;
    for(let i=0;i<this.prog.length;i++){
      const r=this.prog[i], k=r.kind;
      if(k==='standalone'){ if(r.ins!=='NOP') break; continue; }
      if(k==='load'){ if(prevKind===null||prevKind==='output'){blk=[];mps=[]} else blk.push(acc); acc=this._contact(r,i) }
      else if(k==='and') acc=acc&&this._contact(r,i);
      else if(k==='or') acc=acc||this._contact(r,i);
      else if(k==='anb') acc=(blk.length?blk.pop():true)&&acc;
      else if(k==='orb') acc=(blk.length?blk.pop():false)||acc;
      else if(k==='mps') mps.push(acc);
      else if(k==='mrd') acc=mps.length?mps[mps.length-1]:acc;
      else if(k==='mpp') acc=mps.length?mps.pop():acc;
      else if(k==='special'){
        if(r.ins==='INV') acc=!acc;
        else if(r.ins==='MEP') acc=this._rise(i,acc);
        else acc=this._fall(i,acc);
      }
      else this._out(r,i,!!acc,dt);
      prevKind=k;
    }
    this.time+=dt; this.scans++;
    this._diff();
  }
  values(){
    const v={};
    for(const d of this.devs){
      const h=devHead(d);
      if(h==='T'||h==='C'){const t=this.tc[d]||{v:0,on:0};v[d]=t.on;v[d+'.v']=t.v}
      else if(WORD.has(h)) v[d]=this.words[d]||0;
      else v[d]=this.bit(d);
    }
    return v;
  }
  _diff(){   // 바뀐 출력·내부 디바이스를 기록 (입력 X는 학생이 바꾼 것이라 따로 기록)
    const cur=this.values(), last=this.last;
    if(last) for(const d of this.devs){
      if(d.startsWith('X')||d.endsWith('.v')) continue;
      if(cur[d]!==last[d]){this.log.push({t:this.time,scan:this.scans,dev:d,from:last[d],to:cur[d]});this.logN++}
    }
    if(this.log.length>200) this.log.splice(0,this.log.length-200);
    this.last=cur;
  }
  note(d){return this.notes[d]||''}
}

/* 예측 문제 정답 계산: 같은 프로그램을 처음 상태에서 시나리오대로 실행 */
function runScenario(text,steps,ask,scanMs){
  scanMs=scanMs||10;
  const s=new LadderSim().load(text); s.reset();
  for(let k=0;k<3;k++) s.scan(scanMs);
  const states=[];
  for(const st of steps||[]){
    for(const [d,v] of Object.entries(st.set||{})) s.setInput(d,v);
    const n=Math.max(3,Math.ceil((st.wait_ms||0)/scanMs));
    for(let k=0;k<n;k++) s.scan(scanMs);
    const snap={}; for(const d of new Set([...(ask||[]),...s.devs.filter(x=>/^[YM]/.test(x)||/^[TC]\d/.test(x))])) snap[d]=s.bit(d);
    states.push(snap);
  }
  const truth={}; (ask||[]).forEach(d=>truth[d]=s.bit(d));
  return {truth,states,unsupported:[...s.unsupported]};
}

root.LadderSim=LadderSim; root.runScenario=runScenario;
if(typeof module!=='undefined') module.exports={LadderSim,runScenario,parse,opName};
})(typeof window!=='undefined'?window:globalThis);
