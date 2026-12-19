"use strict";
const $=id=>document.getElementById(id);
const state={caseId:new URLSearchParams(location.search).get("case")||localStorage.getItem("governed-imaging-case")||"",status:"",files:[],analysis:null,report:null,review:null,triage:null,busy:false,previewUrl:"",historyOffset:0,historyTotal:0,historyLoading:false};
const esc=v=>String(v??"").replace(/[&<>"']/g,c=>({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
const title=v=>String(v||"").replaceAll("_"," ").replace(/\b\w/g,c=>c.toUpperCase());
const pct=v=>v==null||Number.isNaN(Number(v))?"—":`${(Number(v)*100).toFixed(1)}%`;
const num=(v,d=1)=>v==null||Number.isNaN(Number(v))?"—":Number(v).toFixed(d);

function notice(message,type="error"){
  const el=$("notice");el.textContent=message;el.className=`notice ${type}`;el.hidden=false;
  if(type==="success")setTimeout(()=>{if(el.textContent===message)el.hidden=true},4500);
  el.scrollIntoView({behavior:"smooth",block:"nearest"});
}
function clearNotice(){$("notice").hidden=true}
async function api(path,options={}){
  const response=await fetch(path,{headers:options.body instanceof FormData?undefined:{"Content-Type":"application/json"},...options});
  const type=response.headers.get("content-type")||"";
  const body=type.includes("application/json")?await response.json().catch(()=>({})):await response.text();
  if(!response.ok){
    const detail=typeof body==="object"?(body.detail||body.message):body;
    const hints={404:"Check the case ID or complete the previous workflow step.",409:"This action conflicts with the current case status.",503:"The real ICH runtime is unavailable. Install external skp/weights or use the labelled Compose demo stub."};
    throw new Error(`${response.status}: ${detail||response.statusText}${hints[response.status]?" "+hints[response.status]:""}`);
  }
  return body;
}
async function run(button,label,fn){
  if(state.busy)return;state.busy=true;clearNotice();
  const old=button?.textContent;if(button){button.disabled=true;button.classList.add("loading");button.setAttribute("aria-busy","true")}
  try{return await fn()}catch(error){notice(error.message||String(error));throw error}
  finally{state.busy=false;if(button){button.classList.remove("loading");button.removeAttribute("aria-busy");button.textContent=old}renderControls()}
}
function statusClass(status){
  if(["uploaded","passed","valid","completed","accept","draft","routine","approved"].includes(status))return"good";
  if(["requires_review","pending","created","priority","pending_human_approval"].includes(status))return"warn";
  if(["failed","blocked","reject","urgent","escalate","not_approved_modify","not_approved_reject"].includes(status))return"bad";return"neutral";
}
function setStatus(el,status){el.textContent=status?title(status):"No case";el.className=`status ${statusClass(status)}`}
function renderControls(){
  const hasCase=Boolean(state.caseId),uploaded=state.status==="uploaded",reviewable=state.status==="requires_review";
  $("upload").disabled=!hasCase||!state.files.length||state.busy||["requires_review","completed"].includes(state.status);
  $("clear-files").disabled=!state.files.length||state.busy;
  $("analyze").disabled=!uploaded||state.busy;
  $("refresh-case").disabled=!hasCase||state.busy;$("refresh-audit").disabled=!hasCase||state.busy;$("refresh-report").disabled=!hasCase||state.busy;
  ["review-start","review-accept","review-modify","review-reject"].forEach(id=>$(id).disabled=!reviewable||state.busy);
  $("analysis-empty").textContent=!hasCase?"Create a case first.":state.status==="created"?"Upload a CT series first — analysis unlocks automatically.":uploaded?"Ready when you are. One click creates evidence, triage, report and pending review.":state.status==="requires_review"?"Analysis complete. Read the report, then make the human decision.":"Workflow completed. Analysis and review are locked.";
  renderSteps();
}
function renderSteps(){
  const stage=!state.caseId?0:state.status==="created"?1:state.status==="uploaded"?2:state.status==="requires_review"?4:state.status==="completed"?5:0;
  document.querySelectorAll("#steps li").forEach((li,index)=>{li.className=index<stage?"done":index===stage?"current":"";li.setAttribute("aria-current",index===stage?"step":"false")});
  $("progress-bar").style.width=`${stage/5*100}%`;
  const guide=[["Create a case to begin","One clear action at a time. Everything is saved with an audit trail."],["Upload one CT DICOM series","Drop the .dcm slices on the left. We validate modality and series for you."],["Run governed analysis","Evidence, verification, triage and the draft report are created together."],["Read the draft report","Check observations and limitations on the right."],["Human review — your decision","Accept to approve triage, or modify/reject with a reason."],["Workflow complete ✓","Report, triage approval and audit trail are saved in case history."]][stage];
  $("next-step").textContent=guide[0];$("next-step-sub").textContent=guide[1];
  const active=["create","upload","analyze","report","review"][Math.min(stage,4)];
  document.querySelectorAll(".panel.stage").forEach(el=>{el.classList.toggle("active",stage<5&&el.dataset.stage===active);el.classList.toggle("done",["create","upload","analyze","report","review"].indexOf(el.dataset.stage)<stage)});
}
function renderCase(data){
  state.caseId=data.case_id;state.status=data.status;localStorage.setItem("governed-imaging-case",state.caseId);
  $("case-id").value=state.caseId;$("active-case").textContent=state.caseId;$("corner-case").textContent=state.caseId;
  $("active-case-name").textContent=data.name||"";
  setStatus($("case-status"),state.status);$("fact-files").textContent=data.files_uploaded??"—";
  $("fact-series").textContent=data.selected_series_uid||"—";$("fact-series").title=data.selected_series_uid||"";
  renderSteps();renderControls();
}
function renderSeries(data){
  const rows=data.series||[];$("series-wrap").hidden=!rows.length;
  $("series-body").innerHTML=rows.map(s=>`<tr><td class="mono" title="${esc(s.series_instance_uid)}">${esc(String(s.series_instance_uid).slice(-18))}</td><td>${esc(s.series_description||"CT series")}</td><td>${esc(s.slice_count)}</td><td>${s.selected?'<span class="status good">Selected</span>':'<span class="status">Stored</span>'}</td></tr>`).join("");
  if(rows.length)$("viewer-title").textContent=rows.find(s=>s.selected)?.series_description||"Uploaded CT series";
}
function renderMetadata(series,ct,image){
  const spacing=series?.voxel_spacing;
  const values=[
    series?.volume_shape?series.volume_shape.join(" × "):"—",
    spacing?`${num(spacing.slice_spacing_mm,2)} × ${num(spacing.row_spacing_mm,2)} × ${num(spacing.column_spacing_mm,2)} mm`:"—",
    ct?`${num(ct.hu_min,0)} to ${num(ct.hu_max,0)} HU`:"—",
    ct?`${num(ct.hu_mean,1)} HU`:"—",
    series?title(series.series_status):image?"Loaded":"—"
  ];
  document.querySelectorAll("#metadata strong").forEach((el,i)=>{el.textContent=values[i];el.title=values[i]});
  if(image)$("slice-label").textContent=`${image.slice_count} slices · ${image.rows} × ${image.columns}`;
}
async function loadPreview(){
  if(!state.caseId)return;
  const response=await fetch(`/cases/${encodeURIComponent(state.caseId)}/preview?t=${Date.now()}`);
  if(!response.ok)return;
  const blob=await response.blob();if(state.previewUrl)URL.revokeObjectURL(state.previewUrl);
  state.previewUrl=URL.createObjectURL(blob);const img=$("preview");img.src=state.previewUrl;img.hidden=false;$("viewer-empty").hidden=true;$("viewer").classList.remove("empty");
  $("corner-slice").textContent=`Slice ${Number(response.headers.get("X-Slice-Index")||0)+1} / ${response.headers.get("X-Slice-Count")||"—"}`;
}
function countUp(el,value){
  if(value==null||Number.isNaN(Number(value))){el.textContent="—";return}
  if(matchMedia("(prefers-reduced-motion: reduce)").matches){el.textContent=pct(value);return}
  const start=performance.now(),target=Number(value);
  const tick=now=>{const t=Math.min(1,(now-start)/750);el.textContent=pct(target*(1-Math.pow(1-t,3)));if(t<1)requestAnimationFrame(tick)};
  requestAnimationFrame(tick);
}
function renderAnalysis(result){
  state.analysis=result;$("analysis-empty").hidden=true;$("analysis-result").hidden=false;
  const prediction=result.detection_result?.prediction||{};const evidence=result.evidence?.[0]||{};
  countUp($("any-probability"),prediction.any_probability??evidence.confidence);
  setStatus($("evidence-status"),evidence.status||"recorded");
  const subtypes=prediction.subtype_probabilities||prediction.subtypes||{};
  $("subtypes").innerHTML=Object.entries(subtypes).sort((a,b)=>b[1]-a[1]).map(([name,value])=>`<div class="subtype"><span>${esc(name.replaceAll("_"," "))}</span><span class="bar"><i style="--w:${Math.max(0,Math.min(100,Number(value)*100))}%"></i></span><b>${pct(value)}</b></div>`).join("")||'<p class="empty-copy">No subtype probabilities returned.</p>';
  const verification=result.verification||{};$("verification-status").textContent=title(verification.status||"recorded");
  const formatCheck=x=>typeof x==="string"?x:[x.name?title(x.name):"",x.status?`(${x.status})`:"",x.message||""].filter(Boolean).join(" ");
  const checks=[...(verification.checks||[]).map(formatCheck),...(verification.failed_checks||[]).map(x=>`Failed: ${formatCheck(x)}`)];
  $("checks").innerHTML=checks.length?checks.map(x=>`<li>${esc(x)}</li>`).join(""):"<li>Verification record persisted.</li>";
  const warnings=[...(verification.warnings||[]),...(result.detection_result?.warnings||[])];
  $("warnings").hidden=!warnings.length;$("warnings").innerHTML=warnings.map(x=>`<p>${esc(x)}</p>`).join("");
  renderTriage(result.triage||result.report?.triage?.[0]||null);
  $("stub-warning").hidden=!(result.detection_result?.evidence?.model==="demo-stub"||warnings.some(x=>String(x).toLowerCase().includes("demo stub")));
  if(result.report)renderReport(result.report);
  if(result.review)renderReview(result.review);
}

function renderTriage(triage){
  state.triage=triage||null;const panel=$("triage");
  if(!triage){panel.hidden=true;return}
  panel.hidden=false;panel.dataset.level=triage.level||"";
  $("triage-level").textContent=title(triage.level||"recorded");
  setStatus($("triage-approval"),triage.approval_state||(triage.approved_by?"approved":"pending_human_approval"));
  $("triage-reason").textContent=triage.reason||"Governed workflow urgency proposal recorded.";
  $("triage-evidence").textContent=(triage.evidence_ids||[]).join(", ")||"—";
  $("triage-evidence").title=(triage.evidence_ids||[]).join(", ");
  $("triage-verification").textContent=title(triage.verification_status||"not recorded");
  $("triage-approved-by").textContent=triage.approved_by?`Approved by ${triage.approved_by}${triage.approved_at?` · ${new Date(triage.approved_at).toLocaleString()}`:""}`:"Human approval required";
}
function renderReport(report){
  state.report=report;$("report-empty").hidden=true;$("report").hidden=false;
  $("report-id").textContent=report.report_id||"Report";setStatus($("report-status"),report.status);
  $("report-question").textContent=report.clinical_question||"—";
  const observations=report.observations||[];
  $("observations").innerHTML=observations.length?observations.map(o=>`<div class="observation">${o.unverified?'<p><strong>UNVERIFIED — requires human review</strong></p>':""}<p>${esc(o.claim)}</p><small>Confidence ${pct(o.confidence)} · Supporting slices ${(o.supporting_slices||[]).join(", ")||"—"} · Evidence ${esc(o.evidence_id)}${o.verification_status?` · Verification ${esc(o.verification_status)}`:""}</small></div>`).join(""):'<p>No observations are eligible for the draft.</p>';
  const limits=[...(report.uncertainty||[]),...(report.limitations||[]),"Research prototype output; human review is required and this is not a diagnosis."];
  $("limitations").innerHTML=[...new Set(limits)].map(x=>`<li>${esc(x)}</li>`).join("");
}
function renderReview(review){
  state.review=review;if(review.triage)renderTriage(review.triage);setStatus($("review-state"),review.decision||review.status);
  if(review.reviewer_id)$("reviewer").value=review.reviewer_id;
  $("review-result").innerHTML=review.status==="completed"
    ?`<strong>${esc(title(review.decision))}</strong> by ${esc(review.reviewer_id)}${review.intervention_reason?` — ${esc(review.intervention_reason)}`:""}`
    :`Pending review <span class="mono">${esc(review.review_id)}</span>${review.started_at?" · started":""}.`;
}
function renderAudit(events){
  $("audit").innerHTML=events.length?events.map(e=>`<div class="audit-event"><i></i><div><strong>${esc(title(e.action))}</strong><p>${esc(e.actor_type)}${e.actor_id?` · ${esc(e.actor_id)}`:""} · ${esc(e.entity_type)} <span class="mono">${esc(e.entity_id)}</span></p></div><time datetime="${esc(e.timestamp||"")}">${e.timestamp?new Date(e.timestamp).toLocaleString():"—"}</time></div>`).join(""):'<p class="empty-copy">No audit events recorded.</p>';
}
async function refreshCase({quiet=false}={}){
  if(!state.caseId)return;
  const id=encodeURIComponent(state.caseId);const data=await api(`/cases/${id}`);renderCase(data);
  const [series,audit]=await Promise.all([api(`/cases/${id}/series`),api(`/cases/${id}/audit`)]);
  renderSeries(series);renderAudit(audit.events||[]);
  if(data.files_uploaded>0){
    const [image,ct,seriesInfo]=await Promise.all([
      api(`/cases/${id}/image-info`).catch(()=>null),api(`/cases/${id}/ct-data`).catch(()=>null),api(`/cases/${id}/series-info`).catch(()=>null)
    ]);
    renderMetadata(seriesInfo,ct,image);await loadPreview();
  }
  const analysis=await api(`/cases/${id}/analysis`).catch(error=>{if(String(error.message).startsWith("404:"))return null;throw error});
  if(analysis)renderAnalysis(analysis);else $("stub-warning").hidden=false;
  if(!quiet)notice(`Loaded ${state.caseId} · ${title(state.status)}.`,"success");
  renderControls();
}

const HISTORY_PAGE=10;
function historyQuery(offset){
  const params=new URLSearchParams({limit:String(HISTORY_PAGE),offset:String(offset)});
  const q=$("history-search").value.trim(),status=$("history-status").value;
  if(q)params.set("q",q);if(status)params.set("status",status);
  return `/cases?${params}`;
}
function renderHistory(cases,append){
  const list=$("history-list");
  if(!append)list.innerHTML="";
  if(!cases.length&&!append){list.innerHTML='<p class="history-empty">No cases match. Create a case or clear the search.</p>';return}
  list.insertAdjacentHTML("beforeend",cases.map(c=>`
    <button type="button" role="listitem" class="history-item${c.case_id===state.caseId?" active":""}" data-case-id="${esc(c.case_id)}" aria-label="Open ${esc(c.name||c.case_id)}">
      <span class="h-top"><span class="h-name">${esc(c.name||"Unnamed case")}</span><span class="status ${statusClass(c.status)}">${esc(title(c.status))}</span></span>
      <span class="h-id mono">${esc(c.case_id)} · ${c.created_at?new Date(c.created_at).toLocaleDateString():"—"}</span>
      <span class="h-sub"><span>${esc(c.files_uploaded??0)} file(s)</span>${c.triage?`<span>Triage: ${esc(title(c.triage.level))} (${esc(title(c.triage.approval_state))})</span>`:"<span>No triage yet</span>"}<span>${c.report_available?"Report ready":"No report"}</span>${c.review?`<span>Review: ${esc(title(c.review.decision||c.review.status))}</span>`:""}</span>
    </button>`).join(""));
  list.querySelectorAll(".history-item").forEach(el=>el.onclick=()=>openCase(el.dataset.caseId,el));
}
async function loadHistory({append=false}={}){
  if(state.historyLoading)return;state.historyLoading=true;
  const meta=$("history-meta");if(!append){meta.textContent="Loading history…";$("history-list").innerHTML='<div class="skeleton"></div><div class="skeleton"></div>'}
  try{
    const offset=append?state.historyOffset:0;
    const data=await api(historyQuery(offset));
    state.historyTotal=data.total;state.historyOffset=offset+data.cases.length;
    renderHistory(data.cases,append);
    meta.textContent=data.total?`Showing ${state.historyOffset} of ${data.total} case(s), newest first.`:"No cases yet.";
    $("history-more").hidden=!data.has_more;
  }catch(error){
    $("history-list").innerHTML=`<p class="history-error">History unavailable: ${esc(error.message)}</p>`;
    meta.textContent="";$("history-more").hidden=true;
  }finally{state.historyLoading=false}
}
async function openCase(id,button){
  if(!id)return;state.caseId=id;
  try{await run(button,"Loading",()=>refreshCase())}
  catch{state.caseId="";localStorage.removeItem("governed-imaging-case");renderControls()}
  loadHistory();
}
let historyTimer=null;
$("history-search").addEventListener("input",()=>{clearTimeout(historyTimer);historyTimer=setTimeout(()=>loadHistory(),300)});
$("history-search").addEventListener("keydown",e=>{if(e.key==="Enter")loadHistory()});
$("history-search-btn").onclick=()=>loadHistory();
$("history-status").onchange=()=>loadHistory();
$("history-refresh").onclick=()=>loadHistory();
$("history-more").onclick=()=>loadHistory({append:true});
async function health(){
  try{const data=await api("/health");$("health").className="health ok";$("health").innerHTML=`<i></i>API ${esc(data.status)} · v${esc(data.version)}`}
  catch{$("health").className="health bad";$("health").innerHTML="<i></i>API unavailable"}
}
function chooseFiles(fileList){
  state.files=[...fileList].filter(f=>f.name.toLowerCase().endsWith(".dcm"));
  const rejected=fileList.length-state.files.length;
  $("file-summary").textContent=state.files.length?`${state.files.length} DICOM file${state.files.length===1?"":"s"} · ${(state.files.reduce((a,f)=>a+f.size,0)/1048576).toFixed(2)} MB · ${state.files.slice(0,3).map(f=>f.name).join(", ")}${state.files.length>3?"…":""}`:"No valid .dcm files selected";
  if(rejected)notice(`${rejected} non-DICOM file(s) ignored. Only .dcm files are accepted.`,"info");
  renderControls();
}

$("create-case").onclick=async e=>{try{await run(e.currentTarget,"Creating",async()=>{const data=await api("/cases",{method:"POST",body:JSON.stringify({name:$("case-name").value.trim()||null})});state.analysis=null;state.report=null;state.review=null;state.triage=null;$("triage").hidden=true;$("stub-warning").hidden=false;$("analysis-result").hidden=true;$("analysis-empty").hidden=false;$("report").hidden=true;$("report-empty").hidden=false;$("preview").hidden=true;$("viewer-empty").hidden=false;renderCase({...data,files_uploaded:0,selected_series_uid:null});await refreshCase({quiet:true});notice(`Created ${data.case_id}${data.name?` · ${data.name}`:""}. Upload one CT DICOM series next.`,"success");loadHistory()})}catch{}};
$("load-case").onclick=e=>{const id=$("case-id").value.trim();if(!id)return notice("Enter a case ID, for example CASE-0001.","info");openCase(id,e.currentTarget)};
$("case-id").addEventListener("keydown",e=>{if(e.key==="Enter")$("load-case").click()});
$("refresh-case").onclick=async e=>{try{await run(e.currentTarget,"Refreshing",()=>refreshCase())}catch{}};
$("refresh-audit").onclick=async e=>{try{await run(e.currentTarget,"Refreshing",async()=>{const data=await api(`/cases/${encodeURIComponent(state.caseId)}/audit`);renderAudit(data.events||[]);notice("Audit trail refreshed.","success")})}catch{}};
$("refresh-report").onclick=async e=>{try{await run(e.currentTarget,"Reloading",async()=>{renderReport(await api(`/cases/${encodeURIComponent(state.caseId)}/report`));notice("Draft report reloaded from PostgreSQL.","success")})}catch{}};
const drop=$("dropzone"),input=$("files");
drop.onclick=()=>input.click();drop.onkeydown=e=>{if(e.key==="Enter"||e.key===" "){e.preventDefault();input.click()}};
input.onchange=()=>chooseFiles(input.files);
["dragenter","dragover"].forEach(name=>drop.addEventListener(name,e=>{e.preventDefault();drop.classList.add("drag")}));
["dragleave","drop"].forEach(name=>drop.addEventListener(name,e=>{e.preventDefault();drop.classList.remove("drag")}));
drop.addEventListener("drop",e=>chooseFiles(e.dataTransfer.files));
$("clear-files").onclick=()=>{state.files=[];input.value="";$("file-summary").textContent="No files selected";renderControls()};
$("upload").onclick=async e=>{try{await run(e.currentTarget,"Uploading",async()=>{const form=new FormData();state.files.forEach(f=>form.append("files",f));const data=await api(`/cases/${encodeURIComponent(state.caseId)}/upload`,{method:"POST",body:form});state.files=[];input.value="";$("file-summary").textContent=`Uploaded ${data.uploaded_count} file(s)`;await refreshCase({quiet:true});notice(`Validated and uploaded ${data.uploaded_count} DICOM slice(s). Case is ready for analysis.`,"success");loadHistory()})}catch{}};
$("analyze").onclick=async e=>{try{await run(e.currentTarget,"Analysing",async()=>{const result=await api(`/cases/${encodeURIComponent(state.caseId)}/analyze`,{method:"POST",body:JSON.stringify({})});renderAnalysis(result);await refreshCase({quiet:true});renderAnalysis(result);notice(`Analysis verified. ${title(result.triage?.level||"Triage")} triage proposal created; human approval is required.`,"success");loadHistory();document.querySelector(".panel.report")?.scrollIntoView({behavior:"smooth",block:"nearest"})})}catch{await refreshCase({quiet:true}).catch(()=>{})}};
async function review(action,button){
  const reviewer=$("reviewer").value.trim(),reason=$("reason").value.trim();
  if(action!=="start"&&!reviewer)return notice("Reviewer ID is required to complete review.","info");
  if(["modify","reject"].includes(action)&&!reason)return notice(`A reason is required to ${action} the draft.`,"info");
  try{await run(button,"Saving",async()=>{
    const payload={reviewer_id:reviewer||null,reason:reason||null,comments:$("comments").value.split("\n").map(x=>x.trim()).filter(Boolean),modified_observations:$("modified").value.split("\n").map(x=>x.trim()).filter(Boolean).map(observation=>({observation}))};
    const result=await api(`/cases/${encodeURIComponent(state.caseId)}/review/${action}`,{method:"POST",body:JSON.stringify(payload)});
    renderReview(result);await refreshCase({quiet:true});renderReview(result);
    notice(action==="start"?"Human review started and recorded in the audit trail.":`Review completed: ${title(result.decision)}.`,"success");loadHistory();
  })}catch{}
}
$("review-start").onclick=e=>review("start",e.currentTarget);
$("review-accept").onclick=e=>review("accept",e.currentTarget);
$("review-modify").onclick=e=>review("modify",e.currentTarget);
$("review-reject").onclick=e=>review("reject",e.currentTarget);
document.addEventListener("keydown",e=>{
  if(e.target.matches("input,textarea,select")||e.metaKey||e.ctrlKey||e.altKey)return;
  if(e.key.toLowerCase()==="n")$("create-case").click();
  if(e.key.toLowerCase()==="a"&&!$("analyze").disabled)$("analyze").click();
});
(async()=>{await health();loadHistory();if(state.caseId){$("case-id").value=state.caseId;await refreshCase({quiet:true}).catch(()=>{state.caseId="";localStorage.removeItem("governed-imaging-case");renderControls()})}renderControls()})();
