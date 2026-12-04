"use strict";
const $ = s => document.querySelector(s);
const esc = s => String(s ?? "").replace(/[&<>"]/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;"}[c]));
const UNK = '<span class="unk">Unknown</span>';
let DATA = null, SCORES = null, sortKey = null, sortDir = 1;
const MON = ["Jan","Feb","Mar","Apr","May","Jun","Jul","Aug","Sep","Oct","Nov","Dec"];
function fdate(d){ if(!d) return ""; const m=/^(\d{4})-(\d{2})(?:-(\d{2}))?$/.exec(d); if(!m) return esc(d); return (m[3]?(+m[3])+" ":"")+MON[+m[2]-1]+" "+m[1]; }
function fpct(v,dp=2){ return v==null? UNK : (+v).toFixed(dp)+"%"; }
function fbp(v){ if(v==null) return UNK; const n=+v; const s=(n>0?"+":"")+(Math.abs(n)<10&&n%1? n.toFixed(1): Math.round(n))+" bp"; return `<span class="${n>=15?"up":n<=-15?"dn":"hold"}">${s}</span>`; }
function days(d){ if(!d) return null; const t=new Date(d+"T00:00:00Z"), n=new Date(); return Math.round((t - Date.UTC(n.getUTCFullYear(),n.getUTCMonth(),n.getUTCDate()))/864e5); }
function ist(utc){ const d=new Date(utc.replace("Z",":00Z")); return d.toLocaleString("en-IN",{timeZone:"Asia/Kolkata",day:"numeric",month:"short",year:"numeric",hour:"numeric",minute:"2-digit"})+" IST"; }
function link(u,t){ return u? `<a href="${esc(u)}" target="_blank" rel="noopener">${esc(t||"source")}</a>` : esc(t||""); }
function tag(m){ return `<span class="tag ${m}">${m==="true"?"Implied":m==="proxy"?"Proxy":"None"}</span>`; }
function leanCls(l){ return /Hike/.test(l)?"up":/Cut/.test(l)?"dn":/hold/.test(l)?"hold":"unk"; }
function leanHtml(m){ const sub=m.lean_kind==="proxy"?"<small>Proxy lean (includes term premium)</small>":m.lean_kind==="implied"?"<small>from OIS</small>":""; return `<span class="${leanCls(m.lean)}">${esc(m.lean)}</span>${sub}${m.flag?"<small class=\"warn\">⚠ yields predate policy change</small>":""}`; }
function policyText(b){ const p=b.policy; if(!p||p.value==null) return UNK; return p.range? `${(+p.range[0]).toFixed(2)}–${(+p.range[1]).toFixed(2)}%` : fpct(p.value); }

const COLS = [
  {k:"name", t:"Bank", v:b=>b.name, h:b=>`<b>${esc(b.id.toUpperCase())}</b><small>${esc(b.country)}</small>`},
  {k:"policy", t:"Policy rate", v:b=>b.policy?.value, h:b=>`${policyText(b)}<small>${fdate(b.policy?.as_of)}</small>`},
  {k:"lc", t:"Last change", v:b=>b.policy?.last_change?.date||"", h:b=>{const l=b.policy?.last_change; if(!l) return UNK; const bp=Math.round((l.to-l.from)*100); return `${l.date?fdate(l.date):'<span class="unk">Unknown date</span>'}<small>${bp>0?"+":""}${bp} bp</small>`;}},
  {k:"next", t:"Next decision", v:b=>days(b.meetings?.next?.[0]), h:b=>{const d=b.meetings?.next?.[0]; return d? `${fdate(d)}<small>in ${days(d)} days</small>` : UNK;}},
  {k:"method", t:"Method", v:b=>({true:0,proxy:1,none:2})[b.market.method], h:b=>tag(b.market.method)},
  {k:"nbp", t:"Next mtg", v:b=>b.market.next_bp, h:b=>b.market.next_bp==null? '<span class="unk">Not computed</span>' : fbp(b.market.next_bp)+(b.market.prob?`<small>${b.market.prob.p_change}% odds of ${b.market.prob.change_bp>0?"+":""}${b.market.prob.change_bp} bp</small>`:"<small>OIS</small>")},
  {k:"m12", t:"12 months", v:b=>b.market.m12_bp, h:b=>b.market.m12_bp==null? UNK : fbp(b.market.m12_bp)+`<small>${b.market.m12_proxy?"proxy":"OIS fwd"}</small>`},
  {k:"lean", t:"Lean", v:b=>b.market.lean, h:b=>leanHtml(b.market)},
  {k:"cpi", t:"CPI y/y", v:b=>b.macro?.cpi?.value, h:b=>b.macro?.cpi?.value==null? UNK : `${fpct(b.macro.cpi.value,1)}<small>${fdate(b.macro.cpi.as_of)}</small>`},
  {k:"tgt", t:"Target", v:b=>b.macro?.target?.mid, h:b=>b.macro?.target?.mid==null? `<span class="unk" title="${esc(b.macro?.target?.text)}">No point</span>` : (+b.macro.target.mid).toFixed(1)+"%"},
  {k:"real", t:"Real rate", v:b=>b.macro?.real_rate?.value, h:b=>b.macro?.real_rate?.value==null? UNK : fpct(b.macro.real_rate.value)},
  {k:"gdp", t:"GDP y/y", v:b=>b.macro?.gdp?.value, h:b=>b.macro?.gdp?.value==null? UNK : `${fpct(b.macro.gdp.value,1)}<small>${esc(b.macro.gdp.as_of)}</small>`},
];

function renderTable(){
  const banks=[...DATA.banks];
  if(sortKey){ const c=COLS.find(c=>c.k===sortKey); banks.sort((a,b)=>{const x=c.v(a),y=c.v(b); if(x==null&&y==null) return 0; if(x==null) return 1; if(y==null) return -1; return (x>y?1:x<y?-1:0)*sortDir;}); }
  $("#tbl thead").innerHTML="<tr>"+COLS.map(c=>`<th data-k="${c.k}">${c.t}${sortKey===c.k?(sortDir>0?" ▲":" ▼"):""}</th>`).join("")+"</tr>";
  $("#tbl tbody").innerHTML=banks.map(b=>`<tr data-id="${b.id}">`+COLS.map(c=>`<td>${c.h(b)}</td>`).join("")+"</tr>").join("");
  document.querySelectorAll("#tbl th").forEach(th=>th.onclick=()=>{const k=th.dataset.k; sortDir= sortKey===k? -sortDir:1; sortKey=k; renderTable();});
  document.querySelectorAll("#tbl tbody tr").forEach(tr=>tr.onclick=()=>{location.hash="bank="+tr.dataset.id;});
}

function chart(h){
  const P=(h.policy||[]).map(([d,v])=>[Date.parse(d),v]), M=(h.market?.points||[]).map(([d,v])=>[Date.parse(d),v]);
  if(!P.length&&!M.length) return '<p class="unk">Insufficient data for a chart.</p>';
  const all=[...P,...M], W=760,H=260,L=40,R=10,T=10,B=26;
  const x0=Math.min(...all.map(p=>p[0])), x1=Math.max(...all.map(p=>p[0]));
  let y0=Math.min(...all.map(p=>p[1])), y1=Math.max(...all.map(p=>p[1])); const pad=(y1-y0)*.1||.25; y0-=pad; y1+=pad;
  const X=t=>L+(t-x0)/(x1-x0||1)*(W-L-R), Y=v=>T+(y1-v)/(y1-y0)*(H-T-B);
  const step=pts=>pts.map((p,i)=>i? `H${X(p[0]).toFixed(1)}V${Y(p[1]).toFixed(1)}`:`M${X(p[0]).toFixed(1)},${Y(p[1]).toFixed(1)}`).join("");
  const line=pts=>pts.map((p,i)=>(i?"L":"M")+X(p[0]).toFixed(1)+","+Y(p[1]).toFixed(1)).join("");
  let g=""; const n=5; for(let i=0;i<=n;i++){const v=y0+(y1-y0)*i/n; g+=`<line x1="${L}" x2="${W-R}" y1="${Y(v)}" y2="${Y(v)}" stroke="#eee"/><text x="${L-4}" y="${Y(v)+4}" font-size="11" text-anchor="end" fill="#888">${v.toFixed(2)}</text>`;}
  const yrs=[]; for(let y=new Date(x0).getUTCFullYear()+1;y<=new Date(x1).getUTCFullYear();y++) yrs.push(y);
  yrs.forEach(y=>{const t=Date.UTC(y,0,1); g+=`<line x1="${X(t)}" x2="${X(t)}" y1="${T}" y2="${H-B}" stroke="#eee"/><text x="${X(t)}" y="${H-8}" font-size="11" text-anchor="middle" fill="#888">${y}</text>`;});
  return `<svg viewBox="0 0 ${W} ${H}" role="img" aria-label="history chart">${g}${M.length?`<path d="${line(M)}" fill="none" stroke="#b7950b" stroke-width="1.6"/>`:""}${P.length?`<path d="${step(P)}" fill="none" stroke="#1f4e79" stroke-width="2.2"/>`:""}</svg>
  <div class="legend"><i style="background:#1f4e79"></i>Policy rate (%)${M.length?`<i style="background:#b7950b"></i>${esc(h.market.label)} (%)`:""}</div>`;
}

async function renderDetail(id){
  const b=DATA.banks.find(x=>x.id===id); const el=$("#detail");
  if(!b){ el.hidden=true; return; }
  const p=b.policy||{}, m=b.market, mc=b.macro||{}, lc=p.last_change;
  const ten=m.tenors.length? `<table class="kv"><tr><td><b>Tenor</b></td><td class="n"><b>Yield</b></td><td class="n"><b>vs overnight</b></td><td><b>As of / source</b></td></tr>`+
    m.tenors.map(t=>`<tr><td>${esc(t.tenor)}</td><td class="n">${t.yield==null?UNK:(+t.yield).toFixed(3)+"%"}</td><td class="n">${fbp(t.spread_bp)}</td><td class="src">${fdate(t.as_of)} · ${link(t.url,t.source)}</td></tr>`).join("")+"</table>" : '<p class="unk">No market rates available.</p>';
  const recs=(SCORES?.records||[]).filter(r=>r.bank===id);
  el.innerHTML=`<button class="back" onclick="location.hash=''">← All banks</button>
  <h2>${esc(b.name)} <span class="src">${esc(b.country)} · ${esc(b.currency)}</span></h2>
  <div class="grid">
    <div class="card"><div class="src">Policy rate${p.label?" ("+esc(p.label)+")":""}</div><div class="big">${policyText(b)}</div>
      <div class="src">As of ${fdate(p.as_of)} · ${link(p.url,p.source)}</div>
      <div class="note">Last change: ${lc? `${lc.date?fdate(lc.date):"Unknown date (after "+fdate(lc.after)+")"}, ${(+lc.from).toFixed(2)}% → ${(+lc.to).toFixed(2)}% · ${link(lc.url,lc.source)}${lc.note?" · "+esc(lc.note):""}`:UNK}</div></div>
    <div class="card"><div class="src">Next decision dates</div><div class="big">${b.meetings.next[0]?fdate(b.meetings.next[0]):"Unknown"}</div>
      <div class="note">${b.meetings.next.slice(1).map(fdate).join(" · ")}</div>
      <div class="src">${esc(b.meetings.label)} · ${link(b.meetings.url,"official calendar")} (checked ${fdate(b.meetings.checked)})</div></div>
    <div class="card"><div class="src">Market pricing ${tag(m.method)}</div>
      <div>Next meeting: <b>${m.next_bp==null?'<span class="unk">Not computed</span>':fbp(m.next_bp)}</b></div><div class="note">${esc(m.next_note)}</div>
      ${m.prob?`<div class="note">${m.prob.p_no_change}% no change / ${m.prob.p_change}% move to ${(+m.prob.to_rate).toFixed(2)}% · as of ${fdate(m.prob.as_of)} · ${link(m.prob.url,m.prob.source)}</div>`:""}
      <div style="margin-top:6px">12 months: <b>${m.m12_bp==null?UNK:fbp(m.m12_bp)}</b> · Lean: <b class="${leanCls(m.lean)}">${esc(m.lean)}</b>${m.lean_kind==="proxy"?" <span class=\"src\">(Proxy lean, includes term premium)</span>":""}</div>${m.flag?`<div class="note warn">⚠ ${esc(m.flag)}</div>`:""}<div class="note">${esc(m.m12_note)}</div></div>
    <div class="card"><div class="src">Macro context</div>
      <table class="kv">
      <tr><td>CPI y/y</td><td class="n">${mc.cpi?.value==null?UNK:fpct(mc.cpi.value,1)}</td><td class="src">${mc.cpi?.value==null?esc(mc.cpi?.reason||""):fdate(mc.cpi.as_of)+" · "+link(mc.cpi.url,mc.cpi.source)}</td></tr>
      <tr><td>Target</td><td class="n">${mc.target?.mid==null?"–":(+mc.target.mid).toFixed(1)+"%"}</td><td class="src">${esc(mc.target?.text)} · ${link(mc.target?.url,"mandate")}</td></tr>
      <tr><td>CPI vs target</td><td class="n">${mc.cpi_gap==null?UNK:(mc.cpi_gap>0?"+":"")+mc.cpi_gap.toFixed(1)+" pp"}</td><td class="src">computed</td></tr>
      <tr><td>Real policy rate</td><td class="n">${mc.real_rate?.value==null?UNK:fpct(mc.real_rate.value)}</td><td class="src">policy rate − latest CPI y/y</td></tr>
      <tr><td>Real GDP y/y</td><td class="n">${mc.gdp?.value==null?UNK:fpct(mc.gdp.value,1)}</td><td class="src">${mc.gdp?.value==null?"":esc(mc.gdp.as_of)+" · "+link(mc.gdp.url,mc.gdp.source)}</td></tr>
      </table></div>
  </div>
  <h3>Market rates used</h3>
  <div class="note">Overnight benchmark: ${m.overnight? `${typeof m.overnight.value==="number"?(+m.overnight.value).toFixed(3)+"%":esc(m.overnight.value)} · ${fdate(m.overnight.as_of)} · ${link(m.overnight.url,m.overnight.source)}`:UNK}</div>
  <div class="tablewrap">${ten}</div>
  ${m.notes.map(n=>`<p class="note">• ${esc(n)}</p>`).join("")}
  <h3>History since 2023</h3><div id="chart"><p class="note">Loading…</p></div>
  <h3>Track record for this bank</h3>
  ${recs.length? `<table class="kv"><tr><td><b>Meeting</b></td><td class="n"><b>Implied</b></td><td class="n"><b>Actual</b></td><td><b>Lean before</b></td></tr>${recs.map(r=>`<tr><td>${fdate(r.meeting)}</td><td class="n">${r.implied_next_bp==null?"n/a":fbp(r.implied_next_bp)}</td><td class="n">${fbp(r.actual_bp)}</td><td>${esc(r.lean_before)}</td></tr>`).join("")}</table>` : '<p class="unk">Insufficient data: no meeting has been scored yet.</p>'}`;
  el.hidden=false; el.scrollIntoView({behavior:"smooth"});
  try{ const h=await (await fetch(b.history.file+"?v="+DATA.generated_utc)).json(); $("#chart").innerHTML=chart(h);}catch(e){ $("#chart").innerHTML='<p class="unk">History unavailable.</p>'; }
}

function renderTrack(){
  const s=SCORES||{records:[]}; const r=s.records||[];
  const scored=r.filter(x=>x.implied_next_bp!=null);
  let html=`<p class="note">Daily snapshots saved since ${fdate(s.first_snapshot)||"today"} (${s.snapshots||0} so far). Meetings scored: ${r.length}.</p>`;
  if(scored.length<10){ html+=`<p><b class="unk">Insufficient data</b> for an accuracy figure. At least 10 scored meetings with a true implied number are needed (now ${scored.length}).</p>`; }
  else { const mae=scored.reduce((a,x)=>a+Math.abs(x.error_bp),0)/scored.length; html+=`<p>Mean absolute error of next-meeting implied move: <b>${mae.toFixed(1)} bp</b> over ${scored.length} meetings.</p>`; }
  if(r.length) html+=`<div class="tablewrap"><table class="kv"><tr><td><b>Bank</b></td><td><b>Meeting</b></td><td class="n"><b>Implied</b></td><td class="n"><b>Actual</b></td><td><b>Lean before</b></td><td><b>Method</b></td></tr>${r.slice().reverse().map(x=>`<tr><td>${esc(x.bank.toUpperCase())}</td><td>${fdate(x.meeting)}</td><td class="n">${x.implied_next_bp==null?"n/a":fbp(x.implied_next_bp)}</td><td class="n">${fbp(x.actual_bp)}</td><td>${esc(x.lean_before)}</td><td>${tag(x.method)}</td></tr>`).join("")}</table></div>`;
  $("#trackbody").innerHTML=html;
}

function route(){ const m=/bank=([a-z]+)/.exec(location.hash); if(m) renderDetail(m[1]); else { $("#detail").hidden=true; } }

(async()=>{
  try{
    DATA=await (await fetch("data/latest.json?t="+Date.now())).json();
    try{ SCORES=await (await fetch("data/scores.json?t="+Date.now())).json(); }catch(e){ SCORES=null; }
    $("#meta").innerHTML=`Data built ${ist(DATA.generated_utc)}. Each figure shows its own as-of date and source.${DATA.warnings?.length?` <span class="unk">${DATA.warnings.length} source(s) failed on this run; affected fields show Unknown.</span>`:""}`;
    renderTable(); renderTrack(); route(); window.addEventListener("hashchange",route);
  }catch(e){ $("#meta").textContent="Could not load data: "+e; }
})();
