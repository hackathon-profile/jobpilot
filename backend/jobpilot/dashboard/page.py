"""The dashboard page. Dynamic text is only ever inserted with textContent."""
PAGE = r"""<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>JobPilot Monitor</title>
<style>
:root{--bg:#f6f7f9;--card:#fff;--ink:#1b1f24;--mute:#5d6672;--line:#dde1e6;--ok:#14733f;--warn:#9a5b00;--bad:#b3261e;--acc:#1f5eff}
@media (prefers-color-scheme:dark){:root{--bg:#101317;--card:#181c22;--ink:#e8ebef;--mute:#9aa4b1;--line:#2b323b;--ok:#4cc38a;--warn:#e5a63c;--bad:#ff6b61;--acc:#7aa2ff}}
*{box-sizing:border-box}body{margin:0;background:var(--bg);color:var(--ink);font:15px/1.45 system-ui,sans-serif}
header{display:flex;gap:12px;align-items:center;justify-content:space-between;padding:12px 16px;border-bottom:1px solid var(--line);background:var(--card);flex-wrap:wrap}
h1{font-size:17px;margin:0}h2{font-size:14px;margin:0 0 8px;text-transform:uppercase;letter-spacing:.04em;color:var(--mute)}
main{display:grid;grid-template-columns:minmax(0,1.3fr) minmax(0,1fr);gap:16px;padding:16px;max-width:1300px;margin:auto}
@media (max-width:900px){main{grid-template-columns:1fr}}
.card{background:var(--card);border:1px solid var(--line);border-radius:8px;padding:14px}
#kill{background:var(--bad);color:#fff;border:0;border-radius:6px;padding:9px 16px;font-weight:700;font-size:15px;cursor:pointer}
#kill[disabled]{opacity:.5;cursor:default}
.pill{display:inline-block;padding:2px 9px;border-radius:99px;font-size:12px;font-weight:600;border:1px solid var(--line)}
.pill.run{color:var(--acc)}.pill.ok{color:var(--ok)}.pill.bad{color:var(--bad)}
#events{max-height:560px;overflow:auto;font:13px/1.4 ui-monospace,Menlo,monospace}
#public-jobs{display:grid;gap:8px}.job{border:1px solid var(--line);border-radius:6px;padding:9px}.job a{color:var(--acc);font-weight:650}.job small{display:block;color:var(--mute);margin-top:3px}
.ev{padding:4px 0;border-bottom:1px dashed var(--line);display:flex;gap:8px}.ev .t{color:var(--mute);flex:none}
.allowed{color:var(--ok)}.denied,.killed{color:var(--bad)}.note{color:var(--warn)}
.req{border:1px solid var(--warn);border-radius:6px;padding:10px;margin-bottom:10px}
.req dl{margin:6px 0;display:grid;grid-template-columns:130px 1fr;gap:2px 8px;font-size:13px}.req dt{color:var(--mute)}.req dd{margin:0;overflow-wrap:anywhere}
button.act{border:1px solid var(--line);background:var(--card);color:var(--ink);padding:7px 14px;border-radius:6px;font-weight:600;cursor:pointer;margin-right:8px}
button.act.go{background:var(--ok);border-color:var(--ok);color:#fff}
table{width:100%;border-collapse:collapse;font-size:13px}td,th{padding:5px 6px;border-bottom:1px solid var(--line);text-align:left;vertical-align:top}
.mute{color:var(--mute)}
</style></head><body>
<header><div><h1>JobPilot Monitor <span id="run" class="mute"></span></h1>
<span class="mute">Local sandbox only. Every submit needs your approval.</span></div>
<div><span id="status" class="pill run">starting</span> <button id="kill">STOP EVERYTHING</button></div></header>
<main>
<section class="card"><h2>Live activity (audit log)</h2><div id="events"></div></section>
<div style="display:grid;gap:16px;align-content:start">
<section class="card"><h2>Waiting for your approval</h2><div id="pending" class="mute">Nothing waiting.</div></section>
<section class="card"><h2>Sandbox listings</h2><div id="results" class="mute">No results yet.</div></section>
<section class="card"><h2>Public employer listings</h2><p class="mute">Read-only listings from the employer boards you configure. This is not a global job search.</p><button id="load-jobs" class="act go">Load public jobs</button><div id="public-jobs" class="mute" style="margin-top:10px">Not loaded.</div></section>
</div></main>
<script>
const TOKEN="__TOKEN__";
const $=id=>document.getElementById(id);
function el(tag,cls,text){const e=document.createElement(tag);if(cls)e.className=cls;if(text!==undefined)e.textContent=text;return e}
async function post(path,body){const r=await fetch(path,{method:"POST",headers:{"Content-Type":"application/json","X-JobPilot-Token":TOKEN},body:JSON.stringify(body||{})});return r.ok}
$("kill").onclick=async()=>{ if(confirm("Stop the agent now? Browser actions stop immediately.")) { await post("/api/kill"); refresh(); } };
function line(ev){
  const d=el("div","ev"); d.appendChild(el("span","t",ev.ts));
  let txt="",cls="";
  if(ev.event==="tool_call"){const a=Object.entries(ev.args||{}).map(([k,v])=>k+"="+v).join(" ");
    txt=ev.tool+" "+a+" → "+ev.decision+(ev.approval&&ev.approval!=="not_required"&&ev.approval!=="n/a"?" (approval: "+ev.approval+")":"")+(ev.violations&&ev.violations.length?" ["+ev.violations.join(", ")+"]":"");
    cls=ev.decision==="allowed"?"allowed":(ev.decision==="denied"||ev.decision==="killed")?"denied":"note";}
  else if(ev.event==="tool_result"){txt="  result "+ev.tool+": "+(ev.ok?"ok":"failed ("+ev.decision+")");cls=ev.ok?"mute":"denied";}
  else {const d2=Object.entries(ev.detail||{}).map(([k,v])=>k+"="+v).join(" ");txt=ev.event.replace(/_/g," ")+" "+d2;cls=ev.event==="untrusted_content_finding"||ev.event==="approval_requested"?"note":"";}
  d.appendChild(el("span",cls,txt));return d}
function render(s){
  $("run").textContent=s.run;
  const st=$("status"); const fin=s.summary&&s.summary.status;
  $("kill").disabled=!!(s.kill.engaged||fin);
  if(s.kill.engaged){st.textContent="STOPPED by kill switch";st.className="pill bad"}
  else if(fin){st.textContent=fin;st.className="pill "+(fin==="completed"?"ok":"bad")}
  else {st.textContent=s.pending.length?"waiting for you":"running";st.className="pill run"}
  const box=$("events"),stick=box.scrollTop+box.clientHeight>=box.scrollHeight-40;
  box.replaceChildren(...s.events.map(line)); if(stick)box.scrollTop=box.scrollHeight;
  const p=$("pending"); p.replaceChildren();
  if(!s.pending.length){p.className="mute";p.textContent=s.kill.engaged?"Stopped.":"Nothing waiting."}
  else {p.className="";s.pending.forEach(r=>{const c=el("div","req");
    c.appendChild(el("strong","",r.title+" at "+r.company+" ("+r.job_id+")"));c.appendChild(el("div","mute","Fit score "+r.score+" · cover letter by "+(r.cover_source||"?")));
    const dl=el("dl");(r.form||[]).forEach(f=>{dl.appendChild(el("dt","",f.name));dl.appendChild(el("dd","",String(f.value)))});c.appendChild(dl);
    const a=el("button","act go","Approve and submit"),b=el("button","act","Decline");
    a.onclick=async()=>{a.disabled=b.disabled=true;await post("/api/approve",{req_id:r.req_id,decision:"approve"});refresh()};
    b.onclick=async()=>{a.disabled=b.disabled=true;await post("/api/approve",{req_id:r.req_id,decision:"decline"});refresh()};
    c.appendChild(a);c.appendChild(b);p.appendChild(c)})}
  const R=$("results"); R.replaceChildren();
  if(s.summary&&s.summary.results){R.className="";const t=el("table");
    s.summary.results.forEach(r=>{const tr=el("tr");tr.appendChild(el("td","",r.job_id));
      const td=el("td","",(r.title||"?")+" · "+(r.company||"?"));tr.appendChild(td);
      tr.appendChild(el("td",r.outcome==="submitted"?"allowed":"",r.outcome+(r.ref?" "+r.ref:"")));
      const why=el("td","mute",(r.reasons||[]).join(" "));tr.appendChild(why);t.appendChild(tr)});R.appendChild(t);
    const g=s.summary.ground_truth; if(g){R.appendChild(el("p","mute","Sandbox ground truth: claimed == received → "+g.match+"; sensitive fields received → "+(g.sensitive_fields_received_by_portal.length||"none")+". Audit chain: "+(s.summary.audit_chain?s.summary.audit_chain[1]:"?")))}}
  else {R.className="mute";R.textContent="Results appear when the run finishes."}
}
async function loadPublicJobs(){
  const box=$("public-jobs"),btn=$("load-jobs");btn.disabled=true;box.textContent="Loading configured employer boards…";
  try{
    const response=await fetch("/api/jobs"),data=await response.json();box.replaceChildren();
    if(!response.ok){box.textContent=data.error||"Unable to load public jobs.";return}
    if(!data.configured){box.textContent=data.setup||"No employer boards configured.";return}
    box.appendChild(el("p","mute",data.jobs.length+" listings · "+data.sources.length+" boards checked · cached for up to 60 seconds"));
    if(data.errors&&data.errors.length)data.errors.forEach(x=>box.appendChild(el("p","note",(x.source||"source")+" "+(x.board||"")+": "+x.error)));
    data.jobs.forEach(job=>{
      const card=el("div","job"),a=el("a","",job.title||"Untitled role");
      a.href=job.apply_url;a.target="_blank";a.rel="noopener noreferrer";card.appendChild(a);
      card.appendChild(el("small","",(job.company_board||"")+" · "+(job.source||"")+" · "+(job.location||"Location not specified")+" · "+(job.workplace_type||"")));
      if(job.description)card.appendChild(el("p","",job.description.slice(0,260)+(job.description.length>260?"…":"")));
      box.appendChild(card);
    });
    if(!data.jobs.length)box.appendChild(el("p","mute","No open listings were returned by the configured boards."));
    box.appendChild(el("small","mute",data.coverage_note||""));
  }catch(e){box.textContent="Could not load public jobs. Check the server and board configuration."}
  finally{btn.disabled=false}
}
$("load-jobs").onclick=loadPublicJobs;
async function refresh(){try{const r=await fetch("/api/state");render(await r.json())}catch(e){$("status").textContent="dashboard offline";$("status").className="pill bad"}}
refresh();setInterval(refresh,1000);
</script></body></html>"""
