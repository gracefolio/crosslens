const $ = id => document.getElementById(id);
const esc = s => String(s ?? "").replace(/[&<>"']/g, c => `&#${c.charCodeAt(0)};`);
const LABEL = {"신규": "신규", "후속": "후속", "변화 없음": "변동 없음", "비교 불가": "비교 자료 없음"};
const STEP_TEXT = {"수집": "자료 수집 중", "분류": "기사 분류 중", "통합": "중복 기사 통합 중", "비교": "이전 자료 비교 중", "보완": "누락 정보 보완 중", "검증": "출처 검증 중", "분석": "트렌드 분석 중"};
const STEPS = Object.keys(STEP_TEXT);
// 첫 화면: 고른 산업과 직무가 제목에 바로 들어간다
function drawHero() {
  const topic = picked.map(nameOf).join(", ") || "산업", who = {"공통": "핵심"}[role] || role.match(/\(([A-Z&]+)\)/)?.[1] || role;  // 인사(HR)는 HR로 짧게
  $("heroTopic").textContent = topic; $("heroWho").textContent = who;
  $("hero").classList.toggle("long", topic.length > 9 || who.length > 11);
}
const LANES = {press: "국내 언론", world: "해외 뉴스", report: "리포트·통계", release: "보도자료", job: "직무 자료"};
let full = "", notes = {}, lastMode = "live", wide = localStorage.wide !== "", opt, run, role = localStorage.role || "공통", page = 0, slides = [], asking = "", edits = {}, selected, filter = "전체", picked = ["semiconductor"], format = "ppt", kind = "theme", theme = "cobalt", logo = null, logoLight = false, logoSecond = "", busy = false, out;

const NONE = "공통", roleText = () => role === NONE ? "선택 안 함" : role, roleHead = () => role === NONE ? "" : `${role} `;
// 서버에 요청할 때 화면이 가진 분석 결과를 함께 보낸다. 서버가 결과를 잊어도 이어서 쓸 수 있다
const call = (url, data) => fetch(url, {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({run_id: run.run_id, ...data, state: {result: run.result, meta: run.meta, previous: run.previous}})});
const nameOf = id => { for (const g of opt.industries) for (const i of g.items) if (i.id === id) return i.name; };
const toast = t => { $("toast").textContent = t; $("toast").classList.add("show"); clearTimeout(toast.t); toast.t = setTimeout(() => $("toast").classList.remove("show"), 2600); };
const ins = () => run.result.insights[role];
// 산업 트렌드는 직무와 상관없이 같고, 직무를 고르면 트렌드마다 그 직무의 관점이 붙는다
const brief = () => run.result.brief || {summary: "", trends: [], also: []};
const trendOf = t => ({...t, ...edits._trends?.[t.id]});
const lensOf = t => ({change: "", action: "", link: "", job_ids: [], ...ins()?.lens?.[t.id], ...edits._lens?.[role]?.[t.id]});
const basisIds = () => brief().trends.flatMap(t => [...t.event_ids, ...lensOf(t).job_ids]);
const state = e => edits[e.id] ??= {included: e.included, confirmed: false, title: e.title, facts: e.facts.map(f => f.text), insights: {}};
const laneOf = d => d.lane || "release";
const lanesOf = e => [...new Set(e.docs.map(laneOf))];
const tags = e => run.meta.mock ? "" : lanesOf(e).map(l => `<span class="tag" data-lane="${l}">${LANES[l]}</span>`).join(" · ");
const dateOf = e => (e.docs.map(d => d.published || "").sort().pop() || "날짜 미확인").replaceAll("-", ".");
const changed = e => ["후속", "변화 없음"].includes(e.change) ? `<strong>${LABEL[e.change]}</strong>` : "";
const edited = e => { const s = state(e); return s.title !== e.title || s.facts.some((t, i) => t !== e.facts[i].text); };
// 순서: 트렌드의 근거가 먼저, 그다음 리포트에 미리 고른 이슈. 배경 자료는 맨 뒤
const basisAt = e => { const i = basisIds().indexOf(e.id); return i < 0 ? 99 : i; };
const ordered = () => [...evs()].sort((a, b) => !!a.background - !!b.background || basisAt(a) - basisAt(b) || b.included - a.included || (b.change === "후속") - (a.change === "후속") || b.facts.length - a.facts.length);
const evs = () => run.result.events.filter(e => !e.job || e.job === role);  // 다른 직무의 자료는 감춘다
const here = ordered;
const chosen = () => ordered().filter(e => state(e).included);
const blocked = () => chosen().find(e => e.issues.length && !state(e).confirmed);

function look(v) {
  document.documentElement.dataset.look = v; localStorage.look = v; Stream.look(v);
  document.querySelectorAll("#looks button").forEach(b => { b.classList.toggle("on", b.dataset.theme === v); b.setAttribute("aria-pressed", b.dataset.theme === v); });
}
$("looks").onclick = e => { const v = e.target.dataset.theme; if (v) document.startViewTransition ? document.startViewTransition(() => look(v)) : look(v); };
look(document.documentElement.dataset.look);
$("today").textContent = new Date().toLocaleDateString("ko-KR", {year: "numeric", month: "long", day: "numeric", weekday: "long"});

function drawPicker() {
  const q = $("search").value.trim().toLowerCase();
  $("groups").innerHTML = opt.industries.map(g => {
    const all = g.items.filter(i => !q || (g.name + i.name).toLowerCase().includes(q));
    return all.length ? `<h4>${esc(g.name)}</h4><div class="chips">${all.map(i => `<button type="button" data-id="${i.id}" class="${picked.includes(i.id) ? "on" : ""}" aria-pressed="${picked.includes(i.id)}">${esc(i.name)}</button>`).join("")}</div>` : "";
  }).join("") || "<p>검색 결과가 없습니다. 다른 이름으로 검색해 주세요.</p>";
  $("pickCount").textContent = `${picked.length}개 선택 (최대 3개)`;
  $("chosen").innerHTML = `<small>선택한 산업</small>` + (picked.map(id => `<button type="button" data-id="${id}" title="선택 해제">${esc(nameOf(id))}<i>×</i></button>`).join("") || `<span>없음</span>`);
  $("industryNames").textContent = picked.map(nameOf).join(", ") || "산업 선택"; drawHero();
}
$("groups").onclick = e => {
  const id = e.target.dataset.id; if (!id) return;
  if (picked.includes(id)) picked = picked.filter(x => x !== id);
  else if (picked.length >= 3) return toast("산업은 최대 3개까지 선택할 수 있습니다");
  else picked.push(id);
  drawPicker();
};
$("chosen").onclick = e => { const b = e.target.closest("[data-id]"); if (b) { picked = picked.filter(x => x !== b.dataset.id); drawPicker(); } };
$("search").oninput = drawPicker;
$("search").onkeydown = e => { if (e.key === "Enter") e.preventDefault(); };
$("openIndustry").onclick = () => $("industryBox").showModal();
$("openRole").onclick = () => $("roleBox").showModal();
document.querySelectorAll("[data-close]").forEach(b => b.onclick = () => b.closest("dialog").close());
$("company").value = localStorage.company || "";
$("company").onchange = () => { localStorage.company = $("company").value; };

function drawRoles() {
  $("roleName").textContent = roleText(); drawHero(); drawReach();
  const own = opt.roles.includes(role) ? [] : [{name: "직접 입력", roles: [role]}];
  const chip = (r, name = r) => `<button data-role="${esc(r)}" class="${r === role ? "on" : ""}" aria-pressed="${r === role}">${esc(name)}</button>`;
  $("roles").innerHTML = `<div class="chips">${chip(NONE, "선택 안 함 (산업 이슈만)")}</div>` + [...opt.roleGroups, ...own].map(g => `<div><h4>${esc(g.name)}</h4><div class="chips">${g.roles.map(r => chip(r)).join("")}</div></div>`).join("");
}
$("roles").onclick = e => { if (e.target.dataset.role) setRole(e.target.dataset.role); };
$("ownRole").onsubmit = e => { e.preventDefault(); const v = $("ownRoleText").value.trim().replace(/\s+/g, " "); if (v) setRole(v); };
async function setRole(r) {
  role = r; localStorage.role = r; $("roleBox").close(); drawRoles();
  if (!run) return;
  if (run.result.brief && ins()?.lens) return draw();
  const current = run; asking = r; draw();
  try {
    const res = await call("/api/insight", {role: r}), data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    current.result.insights[r] = data.insight; current.result.events = data.events; current.result.job_docs = data.job_docs; current.result.brief = data.brief;
  } catch (e) { toast(e.message); }
  if (asking === r) asking = "";
  if (run === current && role === r) draw();
}

async function loadOptions() {
  opt = await (await fetch("/api/options")).json();
  $("baseline").innerHTML = `<option value="auto">자동 (지난 승인본, 없으면 지난 보도자료)</option>` + opt.baselines.map(b => `<option value="${esc(b.id)}">승인본: ${esc(b.label)}</option>`).join("");
  document.title = opt.name; $("brand").innerHTML = esc(opt.name).replace(/Lens$/, "<b>Lens</b>"); drawRoles(); drawPicker(); drawMaker();  // 로고: Cross는 가늘게, Lens는 굵게
  $("baseline").insertAdjacentHTML("beforeend", `<option value="search">직전 기간 언론 검색</option>`);
  $("openHistory").hidden = !opt.history.length;
  $("runs").innerHTML = opt.history.map(h => `<button data-id="${esc(h.id)}"><b>${esc(h.industry)}</b><span>${h.role === NONE ? "산업 전반" : esc(h.role)}</span><small>${esc(h.period.replaceAll("-", "."))}<br>${esc(h.created.slice(5, 16).replace("-", ".").replace("T", " "))} 분석</small></button>`).join("");
}
$("openHistory").onclick = () => $("historyBox").showModal();
$("runs").onclick = e => { const b = e.target.closest("button"); if (b) { $("historyBox").close(); start("saved", b.dataset.id); } };

function drawReach() {
  document.querySelectorAll("#reach button").forEach(b => { b.classList.toggle("on", !!b.dataset.w === wide); b.setAttribute("aria-pressed", !!b.dataset.w === wide); });
  $("reachText").textContent = wide ? `국내 언론, 해외 뉴스, 리포트·통계, 보도자료${role === NONE ? "" : `, ${role} 이슈`} 통합 분석 (1~2분)` : "보도자료만 분석 (약 30초)";
}
$("reach").onclick = e => { if ("w" in e.target.dataset) { wide = !!e.target.dataset.w; localStorage.wide = e.target.dataset.w; drawReach(); } };
drawReach();
addEventListener("pointermove", e => { const s = document.body.style; s.setProperty("--px", e.clientX / innerWidth - .5); s.setProperty("--py", e.clientY / innerHeight - .5); });
// 찾는 동안: 갈래마다 몇 건을 찾았는지, 어떤 제목인지 바로 보여준다
function drawLanes(mode) {
  document.querySelectorAll(".aura i").forEach(i => i.classList.remove("lit"));
  $("lanes").innerHTML = mode !== "live" ? "" : (wide ? Object.keys(LANES).filter(l => l !== "job" || role !== NONE) : ["release"]).map(l => `<div class="lane" data-lane="${l}"><b>${LANES[l]}<i></i></b><p>검색 중</p></div>`).join("");
}
function foundLane(m) {
  const box = $("lanes").querySelector(`[data-lane="${m.lane}"]`); if (!box) return;
  box.classList.add("in"); document.querySelector(`.aura [data-lane="${m.lane}"]`)?.classList.add("lit"); Stream.wave();
  const text = box.querySelector("p"), count = box.querySelector("i"); let n = 0;
  text.textContent = m.failed ? "수집하지 못했습니다" : m.titles.length ? m.titles[0] : "해당 자료 없음";
  const tick = setInterval(() => { count.textContent = Math.min(n, m.titles.length); if (n++ >= m.titles.length) clearInterval(tick); }, 70);
  if (m.titles.length > 1) { let i = 0; const turn = setInterval(() => { if (!box.isConnected || $("progress").hidden) return clearInterval(turn); text.textContent = m.titles[++i % m.titles.length]; }, 2200); }
}

function progress(name) {
  const at = STEPS.indexOf(name); progress.at = at;
  $("stepText").textContent = STEP_TEXT[name];
  $("steps").innerHTML = STEPS.map((s, i) => `<li class="${i < at ? "done" : i === at ? "now" : ""}"><b>${s}</b><span>${esc(notes[s] || (i === at ? "진행 중" : ""))}</span></li>`).join("");
}
function fail(message, saved, retry) {
  $("alert").hidden = false;
  $("alert").innerHTML = esc(message) + (retry ? ` <button class="link" id="again">다시 시도</button>` : "") + (saved ? ` <button class="link" id="useSaved">최근 결과 보기</button>` : "");
  if (retry) $("again").onclick = () => start(lastMode);
  if (saved) $("useSaved").onclick = () => start("saved");
}
const dots = s => s.replaceAll("-", ".");
async function start(mode, saved_id = "") {
  if (busy) return;
  notes = {}; if (mode !== "saved") lastMode = mode;
  if (mode === "live" && !picked.length) return $("industryBox").showModal();
  busy = true; $("go").disabled = $("demo").disabled = true;
  $("alert").hidden = true; $("work").hidden = $("makebar").hidden = true; document.body.classList.remove("has"); $("progress").hidden = false; progress(STEPS[0]); drawLanes(mode); document.body.classList.toggle("seeking", mode === "live"); Stream.wave(); $("progress").scrollIntoView({behavior: "smooth", block: "center"}); Stream.busy(true); Stream.quiet(false);
  try {
    const res = await fetch("/api/run", {method: "POST", headers: {"Content-Type": "application/json"}, body: JSON.stringify({mode, saved_id, industries: picked, days: +$("days").value, focus: $("focus").value, exclude: $("exclude").value, baseline: $("baseline").value, role, wide, company: $("company").value})});
    if (!res.ok) throw new Error((await res.json()).detail);
    const reader = res.body.pipeThrough(new TextDecoderStream()).getReader();
    let buffer = "", ended = false;
    const handle = m => {
      if (m.type === "step") progress(m.name);
      else if (m.type === "found") foundLane(m);
      else if (m.type === "note") { notes[m.name] = m.text; progress(STEPS[progress.at]); }
      else { ended = true; m.type === "done" ? show(m) : fail(m.message, m.has_saved, true); }
    };
    for (;;) {
      const {value, done} = await reader.read();
      buffer += value || "";
      const lines = buffer.split("\n"); buffer = lines.pop();
      lines.filter(Boolean).forEach(l => handle(JSON.parse(l)));
      if (done) { if (buffer.trim()) handle(JSON.parse(buffer)); break; }
    }
    if (!ended) throw new Error("연결이 끊겼습니다. 다시 시도해 주세요.");
  } catch (e) { fail(e instanceof TypeError ? "서버에 연결할 수 없습니다. 검은 창이 켜져 있는지 확인해 주세요." : e.message, false, true); }
  busy = false; $("go").disabled = $("demo").disabled = false; $("progress").hidden = true; document.body.classList.remove("seeking"); Stream.busy(false); Stream.quiet(!$("work").hidden);
}
$("go").onclick = () => start("live");
$("demo").onclick = () => start("demo");

function show(data) {
  run = data; edits = {}; asking = ""; if (!ins()) role = run.result.insights[run.meta.role] ? run.meta.role : Object.keys(run.result.insights)[0] || NONE; drawRoles(); filter = "전체"; selected = here()[0]?.id;
  document.body.classList.add("has"); $("work").hidden = false; $("alert").hidden = true;
  const m = run.meta;
  $("makebar").hidden = false;
  $("headline").textContent = `${m.industry}${/산업$/.test(m.industry) ? "" : " 산업"} 트렌드`;
  $("subline").textContent = [m.period.replaceAll("-", "."), `비교 대상: ${m.compare || (m.compared ? `지난 보도자료 ${m.compared}건` : "없음 (첫 분석)")}`, m.mock ? "가상 데이터" : "", m.saved ? "저장된 결과" : ""].filter(Boolean).join(" · ");
  if (m.failed?.length) fail(`일부 자료 수집 실패. ${m.failed.join(" / ")}`);
  $("issue").textContent = `${m.industry} 특집`;
  draw(); document.querySelector(".summary").scrollIntoView({behavior: "smooth", block: "start"});
  if (!run.result.brief || !ins()?.lens) setRole(role);  // 예전에 저장한 결과는 열 때 트렌드를 정리한다
}
// 자료가 이슈로 줄어드는 과정을 숫자로 보여준다. 한 이슈에 여러 자료가 묶이므로 두 수는 다르다
function drawStats() {
  const all = evs(), old = all.filter(e => e.background).length, job = all.filter(e => e.job).length, moved = all.filter(e => e.change === "후속").length, ask = all.filter(e => e.issues.length && !state(e).confirmed).length;
  const kinds = Object.keys(LANES).map(l => [LANES[l], new Set(all.flatMap(e => e.docs.filter(d => laneOf(d) === l).map(d => d.id))).size]).filter(([, n]) => n);
  const box = (n, name, more) => `<div><b>${n}</b><span>${name}<small>${more}</small></span></div>`;
  $("stats").innerHTML = box(run.result.article_count + (run.result.job_docs?.[role] || 0), "수집 자료", run.meta.mock ? "가상 기사" : kinds.map(([t, n]) => `${t} ${n}`).join(" · ")) + "<i>→</i>" + box(all.length, "통합 이슈", old ? [`기간 내 ${all.length - old - job}`, job ? `직무 자료 ${job}` : "", `배경 자료 ${old}`].filter(Boolean).join(" · ") : "같은 사건은 하나로") + "<i>→</i>"
    + box(chosen().length, "리포트 선택", moved ? `후속 ${moved}건 포함 여부 확인` : "목록에서 변경 가능") + (ask ? "<i></i>" + box(ask, "확인 필요", "원문 확인 후 사용") : "");
}
function draw() { drawStats(); drawJump(); drawInsight(); drawFilters(); drawList(); drawDetail(); drawMaker(); }
// 결과 화면은 세 구역이다: 01 산업 트렌드, 02 직무 이슈, 03 전체 자료
const sec = (n, title, more) => `<div class="sec" id="sec${n}"><b>0${n}</b><h3>${title}</h3><span>${more}</span></div>`;
function drawJump() {
  const own = role !== NONE;
  $("jump").innerHTML = [[1, "산업 트렌드"], [2, own ? `${esc(role)} 이슈` : "직무 이슈"], [3, "전체 자료"]].map(([n, t]) => `<button data-go="sec${n}"><b>0${n}</b>${t}</button>`).join("")
    + `<span></span><small>직무</small><button class="ghost" id="changeRole">${own ? esc(role) : "선택 안 함"}<i>변경</i></button>`;
  $("changeRole").onclick = () => $("roleBox").showModal();
}
$("jump").onclick = e => { const b = e.target.closest("[data-go]"); if (b) $(b.dataset.go).scrollIntoView({behavior: "smooth"}); };
function drawInsight() {
  const b = brief(), byId = Object.fromEntries(evs().map(e => [e.id, e])), wait = asking === role, own = role !== NONE;
  const lens = t => {
    if (!own) return "";
    const l = lensOf(t), head = `<b>${esc(role)} 인사이트${!wait && l.change && l.link === "추론" ? ` <em class="guess">추론</em>` : ""}</b>`;
    if (wait) return `<div class="lens busy">${head}<p class="dots">분석 중</p><i></i><i></i></div>`;
    return l.change || l.action ? `<div class="lens">${head}${l.change ? `<p>${esc(l.change)}</p>` : ""}${l.action ? `<p class="todo"><span>실행 과제</span>${esc(l.action)}</p>` : ""}</div>` : `<div class="lens none">${head}해당 사항 없음</div>`;
  };
  const card = (raw, i) => {
    const t = trendOf(raw), base = [...t.event_ids, ...lensOf(raw).job_ids].map(id => byId[id]).filter(Boolean), out = t.event_ids.some(id => byId[id] && !state(byId[id]).included), touched = base.some(edited);
    return `<div class="point glass trend" style="--i:${i}"><div class="no"><span>트렌드 ${i + 1}${new Set(t.event_ids.flatMap(id => (byId[id]?.docs || []).map(d => d.media))).size === 1 ? `<em class="guess" title="한 매체의 자료만 근거로 삼은 트렌드입니다">단일 출처</em>` : ""}</span><button class="link" data-edit="${t.id}">편집</button></div><h4>${esc(t.headline)}</h4><p>${esc(t.now)}</p>${t.why ? `<p class="more2"><b>배경</b>${esc(t.why)}</p>` : ""}${t.next ? `<p class="more2"><b>전망</b>${esc(t.next)}</p>` : ""}
      ${out ? `<p class="check2 w">근거 이슈 제외 · 리포트 미포함</p>` : touched ? `<p class="check2 w">근거 이슈 수정 · 내용 확인 필요</p>` : ""}
      <div class="from"><small>근거</small>${base.map(e => `<button data-id="${e.id}" title="근거 자료 보기">${esc(state(e).title)}</button>`).join("")}</div>
      <details class="proof"><summary>근거 문장 ${base.reduce((n, e) => n + state(e).facts.length, 0)}</summary>${base.map(e => state(e).facts.map(f => `<p>${esc(f)}<small>${esc([...new Set(e.docs.map(d => d.media))].slice(0, 3).join(", "))}</small></p>`).join("")).join("")}</details>${lens(raw)}</div>`;
  };
  const picks = (ins()?.picks || []).map(p => [p, byId[p.event_id]]).filter(([, e]) => e);
  const body = !run.result.brief ? (wait ? `<div class="points"><div class="point glass wait"></div><div class="point glass wait"></div><div class="point glass wait"></div></div>` : `<p class="hint">트렌드 생성 실패 <button class="link" id="retry">다시 시도</button></p>`)
    : !b.trends.length ? `<p class="hint">공통 트렌드 없음 · 전체 자료에서 이슈별 내용을 확인해 주세요.</p>`
    : `<p class="oneline"><small>핵심 요약</small>${esc(edits._summary ?? b.summary)}</p><div class="points">${b.trends.map(card).join("")}</div>`;
  const second = !own ? sec(2, "직무 이슈", "직무별 인사이트 · 업계 소식 · 제도 변화") + `<div class="empty"><span>직무 선택 시 트렌드별 인사이트과 직무 이슈를 제공합니다.</span><button class="ghost" id="addRole">직무 선택</button></div>`
    : sec(2, `${esc(role)} 이슈`, "업계 소식 · 제도 변화 · 최근 30일") + (wait ? `<p class="hint dots">직무 이슈 검색 중 · 30~40초</p><div class="points"><div class="point glass wait"></div><div class="point glass wait"></div><div class="point glass wait"></div></div>` : !run.result.brief ? ""
    : picks.length ? `<div class="points">${picks.map(([p, e], i) => `<div class="point glass pick ${state(e).included ? "" : "out"}" style="--i:${i}"><h4>${esc(state(e).title)}${p.link === "추론" ? ` <em class="guess">추론</em>` : ""}</h4><p>${esc(p.changed)}</p>${p.todo ? `<p class="todo"><span>실행 과제</span>${esc(p.todo)}</p>` : ""}<div class="from"><small>출처</small><button data-id="${e.id}" title="근거 자료 보기">${esc(e.docs[0].media)} · ${dateOf(e)}</button></div></div>`).join("")}</div>` : `<p class="hint">최근 30일 내 해당 이슈 없음</p>`);
  $("insight").innerHTML = sec(1, "산업 트렌드", "핵심 흐름 · 직무와 무관하게 동일") + body + second;
  if ($("addRole")) $("addRole").onclick = () => $("roleBox").showModal();
  if ($("retry")) $("retry").onclick = () => setRole(role);
}
$("insight").onclick = e => { if (e.target.dataset.id) reveal(e.target.dataset.id); if (e.target.dataset.edit) editTrend(e.target.dataset.edit); };
// 트렌드와 직무 관점은 리포트에 넣기 전에 고쳐 쓸 수 있다
function editTrend(id) {
  const raw = brief().trends.find(t => t.id === id), t = trendOf(raw), l = lensOf(raw), own = role !== NONE;
  const row = (k, name, v, big) => `<label>${name}${big ? `<textarea data-k="${k}">${esc(v)}</textarea>` : `<input data-k="${k}" value="${esc(v)}">`}</label>`;
  $("trendFields").innerHTML = (id === "T1" ? row("summary", "핵심 요약", edits._summary ?? brief().summary) : "") + row("headline", "제목", t.headline) + row("now", "현황", t.now, 1) + row("why", "배경", t.why, 1) + row("next", "전망", t.next, 1) + (own ? row("change", `${esc(role)} 인사이트`, l.change, 1) + row("action", "실행 과제", l.action, 1) : "");
  $("trendSave").onclick = () => {
    const v = Object.fromEntries([...document.querySelectorAll("#trendFields [data-k]")].map(x => [x.dataset.k, x.value.trim()]));
    (edits._trends ??= {})[id] = {headline: v.headline || raw.headline, now: v.now || raw.now, why: v.why, next: v.next};
    if (own) ((edits._lens ??= {})[role] ??= {})[id] = {change: v.change, action: v.action};
    if (v.summary) edits._summary = v.summary;
    $("trendBox").close(); drawInsight(); drawMaker(); toast("저장했습니다");
  };
  $("trendBox").showModal();
}
const match = (e, f) => f === "전체" || (f === "트렌드 근거" ? basisAt(e) < 99 : f === "리포트 선택" ? state(e).included : f === "확인 필요" ? e.issues.length > 0 : f === "원문 대조" ? e.facts.length && e.facts.every(x => !x.summary) : f === "배경 자료" ? !!e.background : Object.values(LANES).includes(f) ? lanesOf(e).some(l => LANES[l] === f) : LABEL[e.change] === f);
function reveal(id) { if (!evs().some(x => x.id === id)) return; filter = "전체"; drawFilters(); choose(id); $("sec3").scrollIntoView({behavior: "smooth"}); }
function drawFilters() {
  $("lhead").innerHTML = sec(3, "전체 자료", `수집 이슈 ${evs().length}건 · 선택 항목만 리포트 포함`);
  const names = ["전체", "트렌드 근거", "리포트 선택", "후속", "변동 없음", "확인 필요", ...(run.meta.wide ? ["원문 대조", ...Object.values(LANES), "배경 자료"] : [])];
  $("filters").innerHTML = names.map(f => [f, here().filter(e => match(e, f)).length]).filter(([, n]) => n).map(([f, n]) => `<button class="${f === filter ? "on" : ""}" aria-pressed="${f === filter}" data-f="${f}">${f} ${n}</button>`).join("");
}
$("filters").onclick = e => { if (e.target.dataset.f) { filter = e.target.dataset.f; drawFilters(); drawList(); } };
function drawList() {
  const shown = here().filter(e => match(e, filter)), part = (name, more, test) => [name, more, shown.filter(test)], used = e => basisAt(e) < 99;
  const groups = [part("트렌드 근거", "", used), part("그 밖의 이슈", "", e => !used(e) && !e.background && !e.job), part(`${role} 자료`, ", 최근 30일", e => !used(e) && e.job), part("배경 자료", ", 분석 기간 이전 발행", e => !used(e) && e.background)].filter(g => g[2].length);
  if (!groups.length) $("list").innerHTML = `<p class="hint">해당 이슈 없음</p>`;
  else $("list").innerHTML = groups.map(([name, more, list]) => `<h4>${esc(name)} <small>${list.length}건${more}</small></h4>` + list.map((e, i) => {
    const s = state(e), info = [changed(e), dateOf(e), e.job ? `${esc(e.scope === "업계" ? "업계" : "업종 공통")} · ${esc(e.docs[0].media)}` : tags(e), e.issues.length ? `<span class="w">${s.confirmed ? "확인 완료" : "확인 필요"}</span>` : ""];
    return `<div class="card ${e.id === selected ? "on" : ""} ${s.included ? "" : "off"}" style="--i:${i}" data-id="${e.id}"><input type="checkbox" ${s.included ? "checked" : ""} aria-label="리포트에 넣기" title="리포트에 넣기"><button><b>${esc(s.title)}</b><span class="meta">${info.filter(Boolean).join(" · ")}</span></button></div>`;
  }).join("")).join("");
}
$("list").onclick = e => {
  const card = e.target.closest(".card"); if (!card) return;
  const ev = evs().find(x => x.id === card.dataset.id);
  if (e.target.type === "checkbox") { state(ev).included = e.target.checked; card.classList.toggle("off", !e.target.checked); drawStats(); drawInsight(); return drawMaker(); }
  choose(ev.id);
  if (innerWidth <= 900) $("detail").scrollIntoView({behavior: "smooth"});
};
function choose(id) {
  selected = id;
  const change = () => { drawList(); drawDetail(); $("detail").scrollTop = 0; };
  $("list").classList.add("calm"); document.startViewTransition ? document.startViewTransition(change) : change();
}
document.addEventListener("pointermove", e => {
  const box = e.target.closest?.(".card,.point"); if (!box) return;
  const r = box.getBoundingClientRect(); box.style.setProperty("--mx", `${e.clientX - r.left}px`); box.style.setProperty("--my", `${e.clientY - r.top}px`);
});
// 타임라인: 이 일이 어떻게 여기까지 왔는지 날짜순으로 보여준다
let seeking = "";
function storyBox(e) {
  if (run.meta.mock) return "";
  const rows = run.result.stories?.[e.id];
  if (!rows) return `<div class="askstory"><div><b>타임라인</b><span>발생부터 현재까지 날짜순 경과</span></div><button class="ghost" id="findStory" ${seeking === e.id ? "disabled" : ""}>${seeking === e.id ? "찾는 중 (약 10초)" : "경과 보기"}</button></div>`;
  return `<h4>타임라인</h4>` + (rows.length > 1 ? `<ol class="story">${rows.map((r, i) => `<li class="${i === rows.length - 1 ? "now" : ""}"><time>${dots(r.date)}</time><div><b>${esc(r.what)}</b><a target="_blank" rel="noopener" href="${/^https?:/.test(r.url) ? esc(r.url) : "#"}">${esc(r.publisher)} ↗</a></div></li>`).join("")}</ol>` : `<p class="hint">이전 경과 없음 (신규 이슈)</p>`);
}
async function findStory(id) {
  const current = run; seeking = id; drawDetail();
  try {
    const res = await call("/api/story", {event_id: id}), data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    (current.result.stories ??= {})[id] = data;
  } catch (e) { toast(e.message); }
  seeking = ""; if (run === current) drawDetail();
}
function drawDetail() {
  const e = evs().find(x => x.id === selected); $("detail").hidden = !e; if (!e) return;
  const s = state(e), docs = Object.fromEntries(e.docs.map(d => [d.id, d])), home = brief().trends.filter(t => [...t.event_ids, ...lensOf(t).job_ids].includes(e.id)).map(t => trendOf(t).headline);
  const safe = u => /^https?:\/\//.test(u) ? esc(u) : "#";
  $("detail").innerHTML = `
    <span class="meta">${[changed(e), e.background ? "배경 자료" : "", dateOf(e), tags(e)].filter(Boolean).join(" · ")}</span><h2>${esc(s.title)}</h2>
    ${home.length ? `<p class="home"><b>트렌드 근거</b>${home.map(esc).join(" · ")}</p>` : ""}
    ${e.issues.length ? `<div class="warnbox"><b>확인 필요</b> ${esc(e.issues.map(i => i.detail).join(", "))}<label class="check"><input type="checkbox" id="confirm" ${s.confirmed ? "checked" : ""}>원문 확인 완료</label></div>` : ""}
    ${storyBox(e)}
    <h4>주요 내용</h4>
    ${s.facts.length ? s.facts.map((t, i) => { const f = e.facts[i]; return `<div class="fact">${esc(t)}${t !== f.text ? " <small>(수정됨)</small>" : ""}${f.quotes.length ? `<details><summary><span class="ok">원문 대조</span> ${esc(docs[f.source_id]?.media)}</summary>${f.quotes.map(q => `<mark>${esc(q)}</mark>`).join("<br>")}</details>` : `<small class="how"><span>검색 요약</span> ${esc(docs[f.source_id]?.media)}</small>`}</div>`; }).join("") : `<p class="fact">원문 확인 내용 없음</p>`}
    ${e.facts.some(f => f.summary) ? `<p class="weak">'검색 요약'은 원문 미대조 문장입니다. 인용 전 원문 확인이 필요합니다.</p>` : ""}
    ${e.before ? `<h4>이전 자료와 비교</h4><div class="shift"><div><small>이전</small><b>${esc(e.before)}</b>${e.prev_url ? `<br><a class="link" target="_blank" rel="noopener" href="${safe(e.prev_url)}">이전 자료</a>` : ""}</div><svg viewBox="0 0 58 34" aria-label="에서"><path d="M3 27h16c9 0 9-19 18-19h16M46 2l8 6-8 6"/></svg><div class="n"><small>현재</small><b>${esc(e.after)}</b></div></div>` : ""}
    <h4>출처</h4>
    ${e.docs.map(d => `<a class="src" target="_blank" rel="noopener" href="${safe(d.url)}"><span>${esc(d.original_title || d.title)}<small>${esc(d.media)}${d.kind ? ` · ${esc(d.kind)}` : ""} · ${d.published || "날짜 미확인"}${d.is_mock ? " · 가상 기사" : ""}</small></span><span>원문 ↗</span></a>`).join("")}
    <details ${e.log.some(l => /^(추가 조회:|AI의 선택)/.test(l)) ? "open" : ""}><summary>분석 이력</summary><ol class="log">${e.log.map(l => `<li class="${/^(추가 조회:|AI의 선택)/.test(l) ? "ai" : ""}">${esc(l)}</li>`).join("")}</ol></details>
    <details id="editBox"><summary>편집</summary><div class="edit"><label>제목<input id="eTitle" value="${esc(s.title)}"></label>${s.facts.map((t, i) => `<label>주요 내용 ${i + 1}<textarea data-i="${i}">${esc(t)}</textarea></label>`).join("")}<button class="ghost" id="eSave">저장</button></div></details>`;
  if ($("findStory")) $("findStory").onclick = () => findStory(e.id);
  if ($("confirm")) $("confirm").onchange = x => { s.confirmed = x.target.checked; if (s.confirmed) s.included = true; drawStats(); drawList(); drawMaker(); };
  $("eSave").onclick = () => {
    s.title = $("eTitle").value.trim() || e.title;
    document.querySelectorAll(".edit [data-i]").forEach(t => { if (t.value.trim()) s.facts[+t.dataset.i] = t.value.trim(); });
    drawInsight(); drawList(); drawDetail(); toast("저장했습니다");
  };
}
const design = () => kind === "theme" ? {kind, theme, full: !!full} : {kind, full: !!full, color: $("color").value, company: $("brandName").value, logo};
function drawMaker() {
  document.querySelectorAll("#formats button").forEach(b => b.classList.toggle("on", b.dataset.f === format));
  document.querySelectorAll("#kinds button").forEach(b => b.classList.toggle("on", b.dataset.k === kind));
  $("designBox").hidden = format === "text"; $("themes").hidden = kind !== "theme"; $("custom").hidden = kind !== "custom";
  $("themes").innerHTML = opt.themes.map(t => `<button data-t="${t.id}" class="${t.id === theme ? "on" : ""}" style="--c:${t.color}"><i></i>${esc(t.name)}</button>`).join("");
  $("lengthBox").hidden = format !== "ppt";
  document.querySelectorAll("#lengths button").forEach(b => b.classList.toggle("on", b.dataset.l === full));
  if (!run) return;
  const c = kind === "theme" ? opt.themes.find(t => t.id === theme).color : $("color").value;
  const brand = kind === "custom" && logo ? `<img src="${logo}" alt="" class="${logoLight ? "light" : ""}">` : kind === "custom" && $("brandName").value ? `<small class="name">${esc($("brandName").value)}</small>` : `<small class="name word">${opt.symbol}<span>${esc(opt.name).replace(/Lens$/, "<b>Lens</b>")}</span></small>`;
  const list = chosen(), ids = new Set(list.map(e => e.id)), tr = brief().trends.filter(t => t.event_ids.every(i => ids.has(i))), second = kind === "custom" ? logoSecond : opt.themes.find(t => t.id === theme).second;
  const art = `<img class="art" alt="" src="/api/art?main=${encodeURIComponent(c)}&second=${encodeURIComponent(second)}${format === "newsletter" ? "&wide=1" : ""}">`;
  $("mini").style.setProperty("--c", c); $("mini").classList.toggle("letter", format === "newsletter");
  $("mini").innerHTML = format === "newsletter" ? `<div>${brand}</div>${art}<div class="b"><b>${esc(run.meta.industry)}<br><i class="tr">TREND REPORT</i></b>${tr.slice(0, 2).map(t => `<p>${esc(trendOf(t).headline)}</p>`).join("")}</div>` : `<div>${brand}<b>${esc(run.meta.industry)}<br><i class="tr">TREND REPORT</i></b><small>${role === NONE ? "산업 전반" : `${esc(role)} 관점`}<br>${run.meta.period.replace(/\d{4}-/g, "").replaceAll("-", ".")}</small></div>${art}`;
  const b = blocked(), seen = role === NONE ? 0 : tr.filter(t => lensOf(t).change || lensOf(t).action).length, picks = (ins()?.picks || []).filter(p => ids.has(p.event_id)).length;
  const count = [`산업 트렌드 ${tr.length}건`, role === NONE ? "" : `${esc(role)} 인사이트 ${seen}건`, picks ? `직무 이슈 ${picks}건` : "", `이슈 ${list.length}건`].filter(Boolean).join(" · ");
  $("lengthText").textContent = full ? "트렌드 + 선택 이슈별 상세 장" : "트렌드 중심 · 그 밖의 이슈는 한 장으로 요약";
  $("inside").innerHTML = `<b>리포트 구성</b><p>${count}</p><ol>${tr.map(t => `<li>${esc(trendOf(t).headline)}</li>`).join("")}</ol>`;
  $("block").hidden = !b; if (b) $("block").textContent = `'${state(b).title}' 원문 확인이 필요합니다. 제외하거나 확인 완료로 표시해 주세요.`;
  $("make").disabled = !list.length || !!b || asking === role;
  $("make").textContent = `승인하고 ${{ppt: "PPT", newsletter: "뉴스레터", text: "텍스트"}[format]} 생성`;
  // 하단 바: 무엇에 관한 리포트인지(이름, 기간, 직무)와 결론 한 줄을 보여 주고, 형식을 바로 고른다
  $("barTitle").textContent = `${run.meta.industry} Trend Report`;
  $("barSub").textContent = [run.meta.period.replace(/\d{4}-/g, "").replaceAll("-", ".").replace(" ~ ", " ~ "), role === NONE ? "산업 전반" : role].join(" · ");
  $("barOne").textContent = tr.length ? (edits._summary ?? brief().summary) || trendOf(tr[0]).headline : "선택한 이슈 중심 리포트";
  document.querySelectorAll("#barFormats button").forEach(x => { x.classList.toggle("on", x.dataset.f === format); x.setAttribute("aria-pressed", x.dataset.f === format); });
  $("openMaker").disabled = !list.length; $("openMaker").textContent = list.length ? "리포트 생성" : "이슈 선택 필요";
}
$("openMaker").onclick = () => { drawMaker(); $("makerBox").showModal(); };
$("barFormats").onclick = e => { if (e.target.dataset.f) { format = e.target.dataset.f; drawMaker(); } };
$("lengths").onclick = e => { if ("l" in e.target.dataset) { full = e.target.dataset.l; drawMaker(); } };
$("formats").onclick = e => { if (e.target.dataset.f) { format = e.target.dataset.f; drawMaker(); } };
$("kinds").onclick = e => { if (e.target.dataset.k) { kind = e.target.dataset.k; drawMaker(); } };
$("themes").onclick = e => { const b = e.target.closest("button"); if (b) { theme = b.dataset.t; drawMaker(); } };
$("brandName").oninput = $("color").oninput = drawMaker;
async function sendLogo(file) {
  if (!file) return;
  const body = new FormData(); body.append("file", file);
  try {
    const res = await fetch("/api/logo", {method: "POST", body}), data = await res.json();
    if (!res.ok) throw new Error(data.detail);
    logo = data.logo; logoLight = data.light; logoSecond = data.colors[1] || ""; $("logoImg").src = logo; $("logoImg").hidden = false; $("dropText").hidden = true; $("color").value = data.colors[0];
    $("logoColors").innerHTML = data.colors.map(c => `<button type="button" data-c="${c}" style="--c:${c}"><i></i>${c}</button>`).join("");
    drawMaker(); toast("로고에서 대표 색을 추출했습니다");
  } catch (e) { toast(e.message); }
}
$("logoFile").onchange = e => { sendLogo(e.target.files[0]); e.target.value = ""; };
$("logoColors").onclick = e => { const b = e.target.closest("button"); if (b) { $("color").value = b.dataset.c; drawMaker(); } };
$("drop").ondragover = e => { e.preventDefault(); $("drop").classList.add("over"); };
$("drop").ondragleave = () => $("drop").classList.remove("over");
$("drop").ondrop = e => { e.preventDefault(); $("drop").classList.remove("over"); sendLogo(e.dataTransfer.files[0]); };

function save() {
  const bytes = Uint8Array.from(atob(out.file), c => c.charCodeAt(0)), a = document.createElement("a");
  a.href = URL.createObjectURL(new Blob([bytes])); a.download = out.filename; a.click(); setTimeout(() => URL.revokeObjectURL(a.href), 5000);
}
$("make").onclick = async () => {
  $("make").disabled = true; $("make").textContent = "생성 중";
  try {
    run.result.events.forEach(state);
    const res = await call("/api/export", {role, format, edits, design: design()});
    out = await res.json(); if (!res.ok) throw new Error(typeof out.detail === "string" ? out.detail : "생성하지 못했습니다. 다시 시도해 주세요.");
    if (format === "ppt") { save(); $("makerBox").close(); toast("PPT를 내려받았습니다"); }
    else {
      $("outTitle").textContent = format === "text" ? "텍스트" : "뉴스레터";
      $("outBody").innerHTML = format === "text" ? "<pre></pre>" : `<iframe sandbox="allow-popups" title="뉴스레터 미리보기"></iframe>`;
      const body = $("outBody").firstChild; format === "text" ? body.textContent = out.text : body.srcdoc = out.text.replace("<head>", '<head><base target="_blank">');
      $("makerBox").close(); $("download").textContent = format === "newsletter" && out.filename.endsWith(".png") ? "이미지 저장" : "파일 저장"; $("copy").textContent = format === "text" ? "복사" : "HTML 복사"; $("output").showModal();
    }
    loadOptions();
  } catch (e) { toast(e.message); }
  drawMaker();
};
$("download").onclick = save;
$("copy").onclick = async () => { await navigator.clipboard.writeText(out.text); toast("복사했습니다"); };
// 발표 화면: 고른 소식만 큰 글씨로 한 장씩 보여준다
function present() {
  const list = chosen(), ids = new Set(list.map(e => e.id)), tr = brief().trends.filter(t => t.event_ids.every(i => ids.has(i))), used = new Set(tr.flatMap(t => [...t.event_ids, ...lensOf(t).job_ids])), own = role !== NONE;
  const view = (name, text, todo) => text || todo ? `<div class="do"><span>${esc(name)}</span><div>${esc(text || todo)}</div></div>` : "";
  slides = [`<p class="k">${esc(run.meta.period)}${run.meta.mock ? " · 가상 데이터" : ""}</p><h2>${esc(run.meta.industry)}<br>Trend Report</h2><p>${esc(edits._summary ?? brief().summary)}</p>`,
    ...tr.map((raw, i) => { const t = trendOf(raw), l = lensOf(raw); return `<p class="k">트렌드 ${i + 1}</p><h2>${esc(t.headline)}</h2><p>${esc(t.now)}</p>${own ? view(`${role} 인사이트`, l.change, l.action) : ""}`; }),
    ...(ins()?.picks || []).filter(p => ids.has(p.event_id)).map(p => `<p class="k">${esc(role)} 이슈</p><h2>${esc(state(evs().find(e => e.id === p.event_id)).title)}</h2><p>${esc(p.changed)}</p>${view("실행 과제", p.todo)}`),
    ...list.filter(e => !used.has(e.id) && !(ins()?.picks || []).some(p => p.event_id === e.id)).map(e => { const s = state(e); return `<p class="k">${e.background ? `배경 자료 · ${dateOf(e)}` : dateOf(e)}${e.before ? ` · ${esc(e.before)} → ${esc(e.after)}` : ""}</p><h2>${esc(s.title)}</h2><p>${esc(s.facts[0] || "")}</p>`; })];
  page = 0; $("stage").showModal(); $("stage").requestFullscreen?.().catch(() => {}); turn(0);
}
function turn(by) {
  page = Math.max(0, Math.min(slides.length - 1, page + by));
  $("slide").innerHTML = slides[page]; $("pageNo").textContent = `${page + 1} / ${slides.length}`; $("prev").disabled = !page; $("next").disabled = page === slides.length - 1;
}
$("present").onclick = present; $("prev").onclick = () => turn(-1); $("next").onclick = () => turn(1);
$("stage").addEventListener("close", () => { if (document.fullscreenElement) document.exitFullscreen(); });
document.addEventListener("fullscreenchange", () => { if (!document.fullscreenElement && $("stage").open) $("stage").close(); });
document.addEventListener("keydown", e => {
  if ($("stage").open) { if (["ArrowRight", "PageDown"].includes(e.key)) turn(1); if (["ArrowLeft", "PageUp"].includes(e.key)) turn(-1); return; }
  if (!run || document.querySelector("dialog[open]") || /INPUT|TEXTAREA|SELECT/.test(e.target.tagName) || !["ArrowDown", "ArrowUp"].includes(e.key)) return;
  const shown = here().filter(x => match(x, filter)), i = shown.findIndex(x => x.id === selected) + (e.key === "ArrowDown" ? 1 : -1);
  if (shown[i]) { e.preventDefault(); choose(shown[i].id); }
});
loadOptions().catch(() => fail("서버에 연결할 수 없습니다. 검은 창이 켜져 있는지 확인해 주세요."));
