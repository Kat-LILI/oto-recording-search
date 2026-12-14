"use strict";

// Keep the selection across refreshes in this tab only. Never persist a signed URL,
// a filename, a question or any part of the transcript in web storage.
const byId = id => document.getElementById(id);
const audio = byId("player");
const question = byId("question");
const seek = byId("seek");
const uploads = document.querySelectorAll("[data-upload]");
const mobile = window.matchMedia("(max-width: 800px)");
const state = {
  jobs: [], selected: null, detail: null, epoch: 0, listRead: 0, searchRead: 0,
  busy: false, ready: false, storage: null, playingId: null, matches: [],
  scope: [], sourceRead: 0, lastSearch: null, pendingView: null,
};
const waiting = job => ["queued", "processing"].includes(job?.status);
const route = id => "/recordings/" + encodeURIComponent(id);
const dom = (tag, className, text) => {
  const el = document.createElement(tag);
  if (className) el.className = className;
  if (text !== undefined) el.textContent = text;
  return el;
};
function icon(name) {
  const ns = "http://www.w3.org/2000/svg";
  const svg = document.createElementNS(ns, "svg");
  const use = document.createElementNS(ns, "use");
  svg.setAttribute("class", "icon");
  svg.setAttribute("aria-hidden", "true");
  use.setAttribute("href", "#i-" + name);
  svg.append(use);
  return svg;
}

const pad = n => String(n).padStart(2, "0");
function clock(seconds) {
  const n = Math.floor(Math.max(0, Number(seconds) || 0));
  const mmss = pad(Math.floor(n / 60) % 60) + ":" + pad(n % 60);
  return n >= 3600 ? Math.floor(n / 3600) + ":" + mmss : mmss;
}
function dateLabel(iso, short = false) {
  const d = new Date(iso);
  if (!Number.isFinite(+d)) return "";
  const day = pad(d.getMonth() + 1) + "." + pad(d.getDate());
  return short ? day : d.getFullYear() + "." + day + " " + pad(d.getHours()) + ":" + pad(d.getMinutes());
}
function elapsed(ms) {
  if (!Number.isFinite(ms)) return "";
  if (ms >= 60000) return Math.floor(ms / 60000) + "분 " + Math.floor(ms % 60000 / 1000) + "초";
  return ms < 1000 ? Math.round(ms) + " ms" : (ms / 1000).toFixed(1) + "초";
}
function remembered() {
  try { return sessionStorage.getItem("oto.active"); } catch { return null; }
}
function remember(id) {
  try {
    if (id) sessionStorage.setItem("oto.active", id);
    else sessionStorage.removeItem("oto.active");
  } catch { /* Private browsing can disable storage. */ }
}

async function api(url, options = {}) {
  let response;
  try {
    response = await fetch(url, {
      mode: "same-origin", referrerPolicy: "same-origin", cache: "no-store",
      signal: AbortSignal.timeout(60000), ...options,
    });
  } catch (err) {
    throw new Error(err.name === "TimeoutError"
      ? "응답이 늦어지고 있어요. 보관함을 새로고침해 주세요."
      : "서버에 연결할 수 없어요. 네트워크 연결을 확인해 주세요.");
  }
  let data;
  try { data = await response.json(); } catch { data = null; }
  if (response.status === 401) { remember(null); window.location.replace("/"); throw new Error("다시 접속해 주세요."); }
  if (!response.ok || !data) {
    const error = new Error(data?.error?.message || "요청을 처리하지 못했어요. 잠시 후 다시 시도해 주세요.");
    error.status = response.status;
    error.requestId = data?.request_id;
    error.code = data?.error?.code;
    throw error;
  }
  return data;
}

let toastTimer;
function toast(message) {
  clearTimeout(toastTimer);
  byId("toast").textContent = message;
  byId("toast").hidden = false;
  toastTimer = setTimeout(() => { byId("toast").hidden = true; }, 2800);
}
function showError(err) {
  byId("error-text").textContent = err.message;
  byId("error-id").textContent = [
    err.status ? "HTTP " + err.status : "", err.code || "",
    err.requestId ? "요청 ID  " + err.requestId : "",
  ].filter(Boolean).join("   ·   ");
  byId("error").hidden = false;
  window.scrollTo(0, 0);
}
function hideError() { byId("error").hidden = true; }
byId("hide-error").onclick = hideError;
byId("open-guide").onclick = () => byId("guide").showModal();

// A modal library on small screens; tab navigation never lands behind it.
function drawer(open, restoreFocus = true) {
  const visible = open && mobile.matches;
  document.body.classList.toggle("drawer-open", visible);
  byId("shade").hidden = !visible;
  byId("main").inert = visible;
  document.querySelector(".mobile").inert = visible;
  byId("open-library").setAttribute("aria-expanded", String(visible));
  if (visible) byId("close-library").focus();
  else if (mobile.matches && restoreFocus) byId("open-library").focus();
}
byId("open-library").onclick = () => drawer(true);
byId("close-library").onclick = byId("shade").onclick = () => drawer(false);
mobile.addEventListener("change", () => drawer(false, false));
document.addEventListener("keydown", event => {
  if (event.defaultPrevented || document.querySelector("dialog[open]")) return;
  if (document.body.classList.contains("drawer-open") && event.key === "Escape") drawer(false);
});

function setBusy(busy) {
  state.busy = busy;
  document.querySelectorAll("[data-pick]").forEach(b => { b.disabled = busy || !state.ready; });
  uploads.forEach(button => { button.disabled = busy || !state.ready; });
  byId("home").disabled = busy;
  byId("open-info").disabled = busy || !state.detail;
  byId("delete").disabled = busy || !state.detail || waiting(state.detail?.recording);
  byId("check-input").disabled = busy || !state.ready;
  for (const id of ["open-clips", "clips-mini", "resume", "compare-home", "compare", "single", "schedule"]) byId(id).disabled = busy;
  for (const button of byId("recordings").querySelectorAll("button")) button.disabled = busy;
}

async function checkHealth() {
  const status = byId("health");
  const wasReady = state.ready;
  try {
    const info = await api("/health");
    if (info.interface !== "351-r2" || !info.model_version?.startsWith("v3.5-")) {
      byId("place").textContent = "버전 불일치";
      showError(new Error("연결된 오토 버전이 바뀌었어요. 이 탭을 새로고침해 주세요."));
      throw new Error("release");
    }
    state.storage = info.storage;
    state.classroom = Boolean(info.classroom);
    const remote = info.storage === "s3";
    byId("place").textContent = remote ? "AWS 서울 · S3" : "이 컴퓨터 · 로컬";
    byId("storage-hint").textContent = remote
      ? "접속번호를 아는 사람이 함께 쓰는 보관함입니다. 개인 녹음은 올리지 마세요."
      : "녹음과 받아쓰기는 이 컴퓨터에서 처리해요. 보관함에서 직접 삭제할 수 있어요.";
    byId("room-exit").hidden = !info.classroom;
    byId("source-badge").textContent = info.storage === "s3" ? "AWS · S3" : "로컬 저장";
    state.ready = Boolean(info.ready);
    status.textContent = state.ready ? "검색 준비됨" : "모델 준비 중";
    status.dataset.state = state.ready ? "ready" : "waiting";
  } catch (err) {
    state.ready = false;
    byId("source-badge").textContent = "연결 확인 중";
    const warming = err.status === 503;
    status.textContent = warming ? "모델 준비 중" : "연결 끊김";
    status.dataset.state = warming ? "waiting" : "offline";
  }
  setBusy(state.busy);
  // The status in the library is out of view on a phone.
  const button = byId("drop-zone").querySelector("button");
  button.replaceChildren(icon(state.ready ? "upload" : "clock"),
    state.ready ? "파일 선택" : status.textContent);
  if (!wasReady && state.ready) refreshLibrary({ initial: true });
  if (!state.ready && !state.jobs.length) byId("list-note").textContent = "연결되면 보관함을 불러와요.";
  setTimeout(checkHealth, state.ready ? 30000 : 3000);
}

const labels = { queued: "대기 중", processing: "처리 중", failed: "처리 실패", completed: "검색 가능" };
function jobLabel(job) {
  const n = job.progress;
  return waiting(job) && Number.isInteger(n) && n >= 0 && n <= 99
    ? labels[job.status] + " " + n + "%" : labels[job.status];
}
const folded = value => value.normalize("NFKC").toLowerCase().replace(/\s/g, "");
const jobById = id => state.jobs.find(j => j.id === id);
const completeJobs = () => state.jobs.filter(j => j.status === "completed");
byId("filter-records").oninput = () => drawLibrary();
byId("resume").onclick = () => {
  const latest = completeJobs()[0];
  if (latest) openJob(latest.id);
};
function drawLibrary() {
  const list = byId("recordings");
  const active = list.contains(document.activeElement) && document.activeElement.dataset.id;
  const rows = [];
  byId("count").textContent = String(state.jobs.length);
  byId("list-note").hidden = state.jobs.length > 0;
  byId("list-note").textContent = "아직 저장된 녹음이 없어요.";
  const finished = completeJobs();
  byId("quick-start").hidden = !finished.length;
  byId("recent-title").textContent = finished[0]?.filename || "";
  byId("compare-home").hidden = finished.length < 2;
  byId("library-filter").hidden = state.jobs.length < 4;
  if (byId("library-filter").hidden) byId("filter-records").value = "";
  const term = folded(byId("filter-records").value);
  for (const job of state.jobs) {
    if (term && !folded(job.filename).includes(term)) continue;
    const item = dom("li");
    const button = dom("button", "record " + job.status);
    button.dataset.id = job.id;
    button.title = job.filename;
    button.disabled = state.busy;
    if (job.id === state.selected) button.setAttribute("aria-current", "true");
    button.classList.toggle("in-scope", state.scope.includes(job.id));
    const kind = waiting(job) ? "clock" : job.status === "failed" ? "warning" : "wave";
    const info = dom("span");
    const summary = [dateLabel(job.created_at, true), clock(job.duration_seconds), jobLabel(job)];
    info.append(dom("span", "title", job.filename), dom("span", "summary", summary.filter(Boolean).join("  ·  ")));
    button.append(icon(kind), info);
    button.onclick = () => openJob(job.id);
    item.append(button);
    rows.push(item);
  }
  if (term && !rows.length) {
    byId("list-note").hidden = false;
    byId("list-note").textContent = "해당 이름의 녹음이 없어요.";
  }
  list.replaceChildren(...rows);
  if (active) {
    const next = Array.from(list.querySelectorAll("button")).find(button => button.dataset.id === active);
    next?.focus({ preventScroll: true });
  }
}
function updateJob(job) {
  const index = state.jobs.findIndex(other => other.id === job.id);
  if (index < 0) state.jobs.unshift(job);
  else if (state.jobs[index].status === job.status && state.jobs[index].progress === job.progress) return;
  else state.jobs[index] = job;
  drawLibrary();
}
let listTimer;
async function refreshLibrary({ manual = false, initial = false } = {}) {
  const read = ++state.listRead;
  clearTimeout(listTimer);
  const refresh = byId("refresh");
  refresh.classList.add("spin");
  try {
    const data = await api("/recordings");
    if (read !== state.listRead) return;
    state.jobs = data.recordings.slice().sort((a, b) => Date.parse(b.created_at) - Date.parse(a.created_at));
    notebook.prune(state.jobs);
    drawLibrary();
    if (initial && state.epoch === 0) {
      const id = remembered();
      if (state.jobs.some(job => job.id === id)) openJob(id);
      else remember(null);
    } else if (state.selected && !jobById(state.selected)) {
      home();
      toast("현재 녹음을 더 이상 열 수 없어요.");
    } else if (state.scope.some(id => !jobById(id))) {
      const remaining = state.scope.filter(id => jobById(id));
      applyScope(remaining.length > 1 ? remaining : []);
      toast("보관함에서 사라진 녹음을 비교 대상에서 뺐어요.");
    } else if (manual) {
      hideError();
      toast("보관함을 새로고침했어요.");
    }
  } catch (err) {
    if (read !== state.listRead) return;
    if (!state.jobs.length) byId("list-note").textContent = "목록을 불러오지 못했어요.";
    if (manual) { drawer(false); showError(err); }
    listTimer = setTimeout(() => refreshLibrary({ initial }), 6500);
    return;
  } finally {
    if (read === state.listRead) refresh.classList.remove("spin");
  }
  if (state.jobs.some(job => waiting(job) && job.id !== state.selected)) {
    listTimer = setTimeout(refreshLibrary, 4500);
  }
}
byId("refresh").onclick = () => refreshLibrary({ manual: true });

let detailTimer;
function switchPage(id) {
  clearTimeout(detailTimer);
  state.sourceRead++;
  state.lastSearch = null;
  state.scope = [];
  state.pendingView = null;
  state.epoch++;
  state.selected = id;
  state.detail = null;
  state.playingId = null;
  resetPlayer();
  resetSearch();
  byId("segments").replaceChildren();
  byId("workspace").hidden = !id;
  byId("welcome").hidden = Boolean(id);
  byId("ready").hidden = true;
  byId("pending").hidden = false;
  byId("open-info").disabled = true;
  byId("delete").disabled = true;
  hideError();
  drawer(false, false);
  drawLibrary();
  remember(id);
  byId("main").focus({ preventScroll: true });
  window.scrollTo(0, 0);
}
function home() {
  switchPage(null);
  byId("name").textContent = byId("name").title = "";
  byId("metadata").textContent = "";
  byId("facts").replaceChildren();
  document.title = "오토 3.5.1 · 녹음 검색";
}
byId("home").onclick = home;

function pending(title, description, failed = false, retry = false) {
  byId("pending-icon").classList.toggle("failed", failed);
  byId("pending-icon").replaceChildren(...(failed ? [icon("warning")] : []));
  byId("pending-title").textContent = title;
  byId("pending-message").textContent = description;
  byId("retry").hidden = !retry;
}
function heading(job) {
  byId("name").textContent = byId("name").title = job.filename;
  const fields = [dateLabel(job.created_at), clock(job.duration_seconds)];
  if (job.status === "completed" && Number.isFinite(job.processing_ms)) {
    fields.push("처리 " + elapsed(job.processing_ms));
  } else {
    fields.push(jobLabel(job));
  }
  byId("metadata").textContent = fields.filter(Boolean).join("   ·   ");
}
// Read these identifiers from the same response as the visible transcript.
// The recording ID is stable while the request ID changes on each GET.
function drawFacts() {
  const data = state.detail;
  if (!data) return;
  const job = data.recording;
  const facts = byId("facts");
  facts.replaceChildren();
  function add(label, value, identifier = false) {
    if (value === undefined || value === null || value === "") return;
    facts.append(dom("dt", null, label), dom("dd", identifier ? "identifier" : null, value));
  }
  add("파일", job.filename);
  add("상태", jobLabel(job));
  add("저장 위치", { local: "로컬 파일", s3: "Amazon S3" }[state.storage]);
  add("녹음 길이", clock(job.duration_seconds));
  add("처리 시도", job.attempts + "회");
  add("받아쓰기", elapsed(job.asr_ms));
  add("검색 준비", elapsed(job.index_ms));
  add("전체 AI 처리", elapsed(job.processing_ms));
  if (lastSeek) {
    add("이동 요청", lastSeek.target.toFixed(3) + "초");
    add("실제 이동", lastSeek.actual.toFixed(3) + "초");
  }
  add("모델 버전", data.model_version, true);
  add("녹음 ID", job.id, true);
  add("조회 요청 ID", data.request_id, true);
  if (state.lastSearch) {
    const x = state.lastSearch;
    add("검색 범위", x.count + "개 녹음");
    add("검색 결과", x.hits + "개 발언");
    add("검색 시간", elapsed(x.ms));
    add("검색 요청 ID", x.id, true);
  }
}
byId("open-info").onclick = () => { drawFacts(); byId("info").showModal(); };
function openJob(id, pendingView = null) {
  if (state.busy) return;
  switchPage(id);
  state.pendingView = pendingView;
  const known = state.jobs.find(job => job.id === id);
  if (known) heading(known);
  pending("녹음을 불러오고 있어요", "");
  pollJob(id, state.epoch);
}
byId("retry").onclick = () => openJob(state.selected);
async function pollJob(id, epoch, failures = 0) {
  try {
    const detail = await api(route(id));
    if (epoch !== state.epoch) return;
    state.detail = detail;
    if (byId("info").open) drawFacts();
    const job = detail.recording;
    heading(job);
    let tips = ["일정 변경", "마감일이 언제야?", "취소된 일정"];
    if (job.filename === "전시 준비 회의.wav") tips = ["최종 영상은 언제까지 올려야 해?", "큰 포스터는 몇 장 인쇄해?", "행사 당일 몇 시에 만나?"];
    else if (job.filename.startsWith("팀 회의")) tips = ["발표 자료 최종본은 언제까지 내야 해?", "시연 영상은 몇 분?", "다음 회의는 어디에서 해?"];
    byId("ask-examples").querySelectorAll("button").forEach((el, i) => el.textContent = tips[i]);
    updateJob(job);
    setBusy(state.busy);
    if (waiting(job)) {
      const title = job.status === "queued"
        ? "녹음을 접수했어요"
        : job.attempts > 1 ? "중단된 녹음을 다시 처리하고 있어요" : "받아쓰기와 검색을 준비하고 있어요";
      pending(title, (job.duration_seconds >= 300 ? "긴 녹음은 처리에 몇 분 이상 걸릴 수 있어요. " : "") +
        "다른 녹음을 열어도 처리는 계속돼요.");
      detailTimer = setTimeout(() => pollJob(id, epoch), 1400);
    } else if (job.status === "completed") {
      byId("pending").hidden = true;
      byId("ready").hidden = false;
      drawTranscript(detail.segments);
      loadAudio(detail);
      renderScope();
      byId("announce").textContent = "검색을 시작할 수 있어요.";
      const view = state.pendingView;
      state.pendingView = null;
      if (view?.ids) applyScope(view.ids, view.query);
      else if (view?.line) playBookmark(id, view.line);
    } else {
      pending("녹음을 처리하지 못했어요", "문제를 확인한 뒤 다른 녹음을 올려주세요.", true);
      showError({ message: job.error?.message || "이 파일의 음성을 분석할 수 없어요.",
        code: job.error?.code, requestId: job.request_id || detail.request_id });
    }
  } catch (err) {
    if (epoch !== state.epoch) return;
    if (err.status === 404) {
      home();
      refreshLibrary();
    } else if (failures < 3 && (!err.status || err.status >= 500)) {
      pending("서버에 다시 연결하고 있어요", "보관함에 접수된 녹음의 상태를 다시 확인해요.");
      detailTimer = setTimeout(() => pollJob(id, epoch, failures + 1), 2500);
      return;
    } else {
      pending("녹음을 불러오지 못했어요", "잠시 후 다시 불러와 주세요.", true, true);
    }
    showError(err);
  }
}

function uploadError(file) {
  if (!/\.(m4a|mp3|wav|aac|flac|ogg)$/i.test(file.name)) return "M4A, MP3, WAV, AAC, FLAC, OGG 중 하나를 선택해 주세요.";
  if (file.size > 100 * 1024 * 1024) return "100 MiB 이하의 녹음을 올려주세요.";
  return "";
}
async function upload(files) {
  if (!files.length || state.busy) return;
  drawer(false);
  hideError();
  if (!state.ready) return showError(new Error("아직 서비스가 준비되지 않았어요. 잠시 후 다시 시도해 주세요."));
  if (files.length !== 1) return showError(new Error("한 번에 녹음 하나만 올려주세요."));
  const file = files[0];
  const issue = uploadError(file);
  if (issue) return showError(new Error(issue));
  state.sourceRead++;
  stopLoop();
  pause();
  const body = new FormData();
  body.append("file", file);
  setBusy(true);
  clearTimeout(toastTimer);
  byId("toast").textContent = "녹음을 올리고 파일을 확인하고 있어요.";
  byId("toast").hidden = false;
  try {
    let data;
    const partSize = 4*1024*1024;
    if (state.classroom && file.size > partSize) {
      const id = crypto.randomUUID().replaceAll("-", "");
      const count = Math.ceil(file.size/partSize);
      for(let i=0; i<count; ++i) {
        byId("toast").textContent="녹음 전송 중  " + (i+1)+" / "+count;
        const piece = new FormData();
        piece.append("file", file.slice(i*partSize, (i+1)*partSize, file.type), file.name);
        data = await api("/room/part/"+id+"/"+i+"/"+count, {method:"POST",body:piece,signal:AbortSignal.timeout(90000)});
      }
    } else {
      data = await api("/recordings", { method: "POST", body, signal: AbortSignal.timeout(300000) });
    }
    setBusy(false);
    updateJob(data.recording);
    openJob(data.recording.id);
    toast(data.reused ? "보관함에 있는 같은 녹음을 열었어요." : "녹음을 접수했어요.");
    refreshLibrary();
  } catch (err) {
    setBusy(false);
    byId("toast").hidden = true;
    showError(err);
  }
}
const fileInput = byId("audio-file");
// Same 36-byte malformed WAV as the downloadable demo. Use the standard
// uploader so that the visible error, code and trace ID all come from the API.
byId("check-input").onclick = () => {
  byId("guide").close();
  upload([new File(["Invalid sample for decode error test"], "오류 확인용.wav", {type: "audio/wav"})]);
};
uploads.forEach(button => { button.onclick = () => fileInput.click(); });
fileInput.onchange = () => {
  const files = Array.from(fileInput.files);
  fileInput.value = "";
  upload(files);
};
let dragLevel = 0;
function cancelDrag() {
  dragLevel = 0;
  byId("drag").hidden = true;
}
window.addEventListener("dragenter", event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  dragLevel++;
  if (!state.busy && !document.querySelector("dialog[open]")) byId("drag").hidden = false;
});
window.addEventListener("dragover", event => {
  if (!event.dataTransfer.types.includes("Files")) return;
  event.preventDefault();
  event.dataTransfer.dropEffect = state.busy ? "none" : "copy";
});
window.addEventListener("dragleave", () => { if (--dragLevel <= 0) cancelDrag(); });
window.addEventListener("dragend", cancelDrag);
window.addEventListener("drop", event => {
  cancelDrag();
  if (!event.dataTransfer.files.length) return;
  event.preventDefault();
  if (!document.querySelector("dialog[open]")) upload(event.dataTransfer.files);
});

const confirmDialog = byId("confirm");
let deleting;
byId("delete").onclick = () => {
  state.sourceRead++;
  stopLoop();
  pause();
  deleting = state.selected;
  byId("confirm-file").textContent = state.detail.recording.filename;
  confirmDialog.returnValue = "";
  confirmDialog.showModal();
};
confirmDialog.onclose = async () => {
  if (confirmDialog.returnValue !== "remove" || !deleting || deleting !== state.selected) return;
  audio.pause();
  setBusy(true);
  try {
    await api(route(deleting), { method: "DELETE" });
    state.jobs = state.jobs.filter(job => job.id !== deleting);
    notebook.prune(state.jobs);
    home();
    toast("녹음을 삭제했어요.");
    refreshLibrary();
  } catch (err) { showError(err); }
  finally { setBusy(false); }
};

// One media element drives the waveform, transcript and result buttons.
let pendingSeek = null;
let lastSeek = null;
let seekTarget = null;
let wantsPlay = false;
let retryUsed = false;
let renewing = false;
let lastPosition = 0;
let mediaVersion = 0;
let segmentRows = new Map();
let activeMatch = null;
let follow = true;
let repeatEntry = null;
let repeatFrame = null;

function stopLoop() {
  if (repeatFrame !== null) cancelAnimationFrame(repeatFrame);
  repeatFrame = null;
  if (repeatEntry) {
    repeatEntry.loop.setAttribute("aria-pressed", "false");
    repeatEntry.loop.title = "이 발언 반복";
    repeatEntry.item.classList.remove("repeating");
  }
  repeatEntry = null;
}
function tickLoop() {
  repeatFrame = null;
  if (!repeatEntry || repeatEntry.rid !== state.selected || audio.paused) return;
  const hit = repeatEntry.hit;
  if (!audio.seeking && pendingSeek === null && audio.currentTime >= Math.min(hit.end + .12, lengthSeconds() - .015)) {
    moveTo(hit.playback_start);
  }
  repeatFrame = requestAnimationFrame(tickLoop);
}
function userSeek(target) {
  state.sourceRead++;
  stopLoop();
  activeMatch = null;
  moveTo(target);
}

function resetPlayer() {
  stopLoop();
  mediaVersion++;
  wantsPlay = retryUsed = renewing = false;
  lastPosition = 0;
  pendingSeek = activeMatch = null;
  lastSeek = seekTarget = null;
  audio.pause();
  audio.removeAttribute("src");
  audio.load();
  segmentRows.clear();
  state.playingId = null;
  syncPlay();
}
function lengthSeconds() {
  const duration = state.detail?.recording.duration_seconds || 0;
  return Number.isFinite(audio.duration) && audio.duration > 0 ? audio.duration : duration;
}
function wavePath(data) {
  if (!data?.length) return "M1 30H999";
  // Keep the tallest peak in each visible band, regardless of source resolution.
  const count = Math.min(162, data.length);
  const peak = Math.max(...data.slice(0, 4096), .001);
  const path = [];
  for (let i = 0; i < count; i++) {
    const first = Math.floor(i * data.length / count);
    const last = Math.floor((i + 1) * data.length / count);
    const value = Math.max(...data.slice(first, last));
    const height = Math.max(.4, Math.min(27, value / peak * 27));
    path.push("M" + ((i + .5) * 1000 / count).toFixed(1) + " " + (30 - height).toFixed(1) + "v" + (2 * height).toFixed(1));
  }
  return path.join("");
}
function loadAudio(detail) {
  byId("peaks").setAttribute("d", wavePath(detail.peaks));
  setSource(detail.audio_url);
  syncTime(0);
}
function setSource(url) {
  if (!url) throw new Error("재생 주소가 없어요. 녹음을 다시 불러와 주세요.");
  mediaVersion++;
  audio.src = url;
  audio.defaultPlaybackRate = Number(byId("speed").value);
  audio.playbackRate = audio.defaultPlaybackRate;
  audio.load();
}
async function renewSource() {
  if (renewing || !state.selected || !state.detail) return;
  if (retryUsed) {
    wantsPlay = false;
    syncPlay();
    showError(new Error("원음을 재생하지 못했어요. 보관함에서 녹음을 다시 열어주세요."));
    return;
  }
  const epoch = state.epoch;
  renewing = retryUsed = true;
  pendingSeek ??= lastPosition;
  try {
    const updated = await api(route(state.selected));
    if (epoch !== state.epoch) return;
    setSource(updated.audio_url);
    if (wantsPlay) startPlayback();
  } catch (err) {
    if (epoch === state.epoch) {
      wantsPlay = false;
      showError(err);
    }
  } finally {
    if (epoch === state.epoch) renewing = false;
  }
}
async function startPlayback() {
  if (!state.detail || byId("ready").hidden) return;
  wantsPlay = true;
  if (audio.error) return renewSource();
  const version = mediaVersion;
  try {
    await audio.play();
  } catch (err) {
    if (version !== mediaVersion || err.name === "AbortError" || renewing || !wantsPlay) return;
    if (err.name === "NotAllowedError") {
      wantsPlay = false;
      showError(new Error("브라우저에서 소리 재생을 멈췄어요. 재생 버튼을 다시 눌러주세요."));
    } else {
      renewSource();
    }
  }
}
function pause() {
  wantsPlay = false;
  audio.pause();
}
function moveTo(seconds, play = false) {
  const target = Math.min(Math.max(0, seconds), lengthSeconds());
  if (audio.readyState >= 1 && !audio.error) {
    pendingSeek = null;
    seekTarget = target;
    audio.currentTime = target;
  } else {
    pendingSeek = target;
  }
  syncTime(target);
  if (play) startPlayback();
}
function togglePlay() {
  state.sourceRead++;
  if (!audio.paused || (renewing && wantsPlay)) pause();
  else {
    if (audio.error) retryUsed = false;
    if (audio.ended) moveTo(0);
    startPlayback();
  }
}
function syncPlay() {
  const playing = !audio.paused;
  const play = byId("play");
  play.replaceChildren(icon(playing ? "pause" : "play"));
  play.title = playing ? "일시 정지" : "재생";
  play.setAttribute("aria-label", play.title);
  syncMatches();
}
function syncTime(time) {
  const total = lengthSeconds();
  if (!total || byId("ready").hidden) return;
  lastPosition = time;
  seek.max = total;
  seek.value = time;
  const stamp = clock(time);
  byId("now").textContent = stamp;
  byId("duration").textContent = clock(total);
  seek.setAttribute("aria-valuetext", stamp + " / " + clock(total));
  const fraction = Math.min(1, Math.max(0, time / total));
  byId("wave").style.setProperty("--progress", (fraction * 100) + "%");
  byId("elapsed").setAttribute("width", String(fraction * 1000));

  const current = state.detail.segments.find(segment => segment.start <= time && time < segment.end);
  if (current?.id !== state.playingId) {
    const old = segmentRows.get(state.playingId);
    old?.classList.remove("active");
    old?.removeAttribute("aria-current");
    state.playingId = current?.id;
    const row = segmentRows.get(current?.id);
    if (row) {
      row.classList.add("active");
      row.setAttribute("aria-current", "true");
      if (follow && !byId("transcript").hidden) scrollTranscript(row);
    }
  }
  syncMatches();
}
// During the short lead-in, show the requested line rather than the prior one.
// A line can appear both as a match and as context on another result card.
function playbackSegmentId() {
  const leadIn = activeMatch && lastPosition >= activeMatch.playback_start &&
    lastPosition < activeMatch.start;
  return leadIn ? activeMatch.segment_id : state.playingId;
}
function syncMatches() {
  const segmentId = playbackSegmentId();
  for (const entry of state.matches) {
    const { hit, item, button } = entry;
    const sameSource = entry.rid === state.selected;
    const active = sameSource && segmentId === hit.segment_id;
    const playing = active && !audio.paused;
    if (entry.active !== active) item.classList.toggle("active", active);
    if (entry.playing !== playing) {
      button.replaceChildren(icon(playing ? "pause" : "play"),
        playing ? "일시 정지" : clock(hit.start) + "부터 듣기");
    }
    entry.active = active;
    entry.playing = playing;
    for (const control of entry.contextButtons) {
      const current = sameSource && segmentId === control.line.segment_id;
      const listening = current && !audio.paused;
      if (control.current !== current) {
        if (current) control.row.setAttribute("aria-current", "true");
        else control.row.removeAttribute("aria-current");
        control.current = current;
      }
      if (control.playing !== listening) {
        control.symbol.lastElementChild.setAttribute("href", listening ? "#i-pause" : "#i-play");
        control.row.title = listening ? "일시 정지" : "이 발언부터 듣기";
        control.row.setAttribute("aria-label", control.label +
          (listening ? " 일시 정지. " : "부터 듣기. ") + control.line.text);
        control.playing = listening;
      }
    }
  }
}
byId("play").onclick = togglePlay;
byId("back").onclick = () => userSeek(lastPosition - 5);
byId("forward").onclick = () => userSeek(lastPosition + 5);
byId("speed").onchange = event => { audio.playbackRate = Number(event.target.value); };
seek.oninput = () => userSeek(Number(seek.value));
audio.addEventListener("loadedmetadata", () => {
  if (pendingSeek !== null) moveTo(pendingSeek);
  else syncTime(audio.currentTime);
});
audio.addEventListener("timeupdate", () => {
  if (pendingSeek === null && !audio.error && audio.readyState >= 1) syncTime(audio.currentTime);
});
audio.addEventListener("seeked", () => {
  if (seekTarget === null || audio.seeking || !audio.readyState) return;
  lastSeek = { target: seekTarget, actual: audio.currentTime };
  seekTarget = null;
});
audio.addEventListener("playing", () => { retryUsed = false; });
audio.addEventListener("play", () => {
  syncPlay();
  if (repeatEntry && repeatFrame === null) tickLoop();
});
audio.addEventListener("pause", syncPlay);
audio.addEventListener("ended", () => {
  if (repeatEntry && repeatEntry.rid === state.selected) moveTo(repeatEntry.hit.playback_start, true);
  else { wantsPlay = false; syncPlay(); }
});
audio.addEventListener("error", () => {
  if (!audio.getAttribute("src") || !audio.error) return;
  renewSource();
});

function scrollTranscript(row) {
  if (!row) return;
  // Only scroll the transcript pane, not the page or a user reading another line.
  const list = byId("segments");
  const rect = row.getBoundingClientRect();
  const bounds = list.getBoundingClientRect();
  if (rect.top < bounds.top || rect.bottom > bounds.bottom) {
    list.scrollTop += rect.top - bounds.top - (bounds.height - rect.height) / 2;
  }
}
function jumpToNow() {
  if (byId("find-line").value) {
    byId("find-line").value = "";
    filterLines();
  }
  follow = true;
  const current = segmentRows.get(state.playingId);
  const next = state.detail?.segments.find(segment => segment.start >= lastPosition);
  const row = current || segmentRows.get(next?.id) || byId("segments").lastElementChild;
  if (row) scrollTranscript(row);
}
function drawTranscript(segments) {
  byId("find-line").value = "";
  byId("line-result").hidden = true;
  segmentRows = new Map();
  follow = true;
  const rows = [];
  for (const segment of segments) {
    const item = dom("li");
    const button = dom("button", "segment");
    button.append(dom("span", "stamp", clock(segment.start)), dom("span", null, segment.text));
    button.onclick = () => {
      state.sourceRead++;
      stopLoop();
      if (!audio.paused && state.playingId === segment.id) pause();
      else {
        activeMatch = null;
        follow = true;
        moveTo(segment.start, true);
      }
    };
    item.append(button, notebook.bookmark(state.selected, segment.id));
    rows.push(item);
    segmentRows.set(segment.id, button);
  }
  byId("segments").replaceChildren(...rows);
  byId("segments").scrollTop = 0;
  notebook.refresh();
}
function filterLines() {
  const term = folded(byId("find-line").value);
  follow = !term;
  let count = 0;
  for (const row of segmentRows.values()) {
    const found = !term || folded(row.lastElementChild.textContent).includes(term);
    row.parentElement.hidden = !found;
    if (found) count++;
  }
  byId("segments").scrollTop = 0;
  byId("line-result").hidden = !term;
  byId("line-result").textContent = count ? count + "개 발언" : "일치하는 발언이 없어요.";
}
byId("find-line").oninput = filterLines;
for (const event of ["wheel", "touchstart", "keydown", "pointerdown"]) {
  byId("segments").addEventListener(event, () => { follow = false; }, { passive: true });
}
byId("jump").onclick = jumpToNow;

const panels = ["results", "transcript"];
function selectPanel(name, focus = false) {
  for (const panel of panels) {
    const tab = byId(panel + "-tab");
    const shown = panel === name;
    tab.setAttribute("aria-selected", String(shown));
    tab.tabIndex = shown ? 0 : -1;
    byId(panel).hidden = !shown;
    if (focus && shown) tab.focus();
  }
  byId("jump").hidden = name !== "transcript";
  byId("search-info").hidden = name !== "results";
  if (name === "transcript") jumpToNow();
}
for (const name of panels) {
  const tab = byId(name + "-tab");
  tab.onclick = () => selectPanel(name);
  tab.onkeydown = event => {
    if (!["ArrowLeft", "ArrowRight", "Home", "End"].includes(event.key)) return;
    event.preventDefault();
    if (event.key === "Home") selectPanel("results", true);
    else if (event.key === "End") selectPanel("transcript", true);
    else selectPanel(name === "results" ? "transcript" : "results", true);
  };
}

function comparing() { return state.scope.length >= 2; }
function renderScope() {
  const mode = comparing();
  byId("single").setAttribute("aria-pressed", String(!mode));
  byId("compare").setAttribute("aria-pressed", String(mode));
  byId("compare-label").textContent = mode ? state.scope.length + "개 비교 · 변경" : "녹음 비교";
  byId("compare").title = mode ? state.scope.map(id => jobById(id)?.filename || "확인할 수 없는 녹음").join("\n") : "같은 질문으로 여러 녹음에서 찾기";
  question.placeholder = mode ? "선택한 녹음에 같은 질문을 해보세요" : "이 녹음에서 어떤 말을 찾고 있나요?";
  drawLibrary();
}
function openPick() {
  if (state.busy) return;
  const files = completeJobs();
  if (files.length < 2) {
    toast("비교하려면 검색 가능한 녹음이 2개 이상 필요해요.");
    return;
  }
  pause();
  state.sourceRead++;
  const current = state.selected;
  const initial = comparing() ? state.scope : [current, ...files.map(f => f.id).filter(id => id !== current)].filter(Boolean).slice(0, 2);
  const list = byId("pick-list");
  list.replaceChildren();
  const fields = [];
  function validate() {
    const count = fields.filter(b => b.checked).length;
    byId("pick-count").textContent = count + " / 5개 선택";
    byId("pick-use").disabled = count < 2 || count > 5;
    fields.forEach(b => { b.disabled = count >= 5 && !b.checked; });
  }
  for (const file of files) {
    const row = dom("label", "pick-row");
    const input = dom("input");
    input.type = "checkbox";
    input.value = file.id;
    input.checked = initial.includes(file.id);
    input.onchange = validate;
    const text = dom("span");
    text.append(dom("strong", null, file.filename),
      dom("small", null, [dateLabel(file.created_at), clock(file.duration_seconds), file.id === current ? "현재 녹음" : ""].filter(Boolean).join("  ·  ")));
    row.append(input, text);
    fields.push(input);
    list.append(row);
  }
  validate();
  byId("pick-use").onclick = () => {
    const ids = fields.filter(b => b.checked).map(b => b.value);
    if (ids.length < 2 || ids.length > 5) return;
    byId("pick").close();
    if (ids.includes(state.selected)) applyScope(ids);
    else openJob(ids[0], {ids, query: question.value});
  };
  byId("pick").showModal();
}
function applyScope(ids, query = question.value) {
  state.scope = ids.slice();
  resetSearch();
  renderScope();
  if (query.trim()) {
    question.value = query;
    byId("clear").hidden = false;
    byId("search-form").requestSubmit();
  } else question.focus();
}
byId("compare-home").onclick = byId("compare").onclick = openPick;
byId("single").onclick = () => { if (comparing()) applyScope([]); else question.focus(); };
for (const btn of byId("ask-examples").querySelectorAll("button")) {
  btn.onclick = () => {
    question.value = btn.textContent;
    byId("clear").hidden = false;
    byId("search-form").requestSubmit();
  };
}

const scheduleFilters = {all:"일정", due:"마감", change:"일정 변경", cancel:"취소된 일정"};
for (const [kind, phrase] of Object.entries(scheduleFilters)) {
  byId("filter-" + kind).onclick = () => scheduleQuery(phrase);
}
byId("schedule").onclick = () => scheduleQuery("일정");
function scheduleQuery(phrase) {
  if (state.busy || byId("search").disabled) return;
  question.value = phrase;
  byId("clear").hidden = false;
  byId("search-form").requestSubmit();
};

function renderMarkers() {
  const markers = byId("markers");
  markers.replaceChildren();
  const total = state.detail?.recording.duration_seconds;
  if (!total) return;
  for (const {rid, hit} of state.matches) {
    if (rid !== state.selected) continue;
    const marker = dom("span");
    marker.style.left = (hit.start / total * 100) + "%";
    marker.style.width = ((Math.min(hit.end, total) - hit.start) / total * 100) + "%";
    markers.append(marker);
  }
}
async function listen(entry, action = "listen", hit = entry.hit) {
  const token = ++state.sourceRead;
  if (action === "loop" && repeatEntry === entry) { stopLoop(); return; }
  if ((action === "listen" || action === "context") && entry.rid === state.selected &&
      !audio.paused && playbackSegmentId() === hit.segment_id) {
    pause();
    return;
  }
  stopLoop();
  const {rid} = entry;
  hideError();
  if (rid !== state.selected) {
    pause();
    entry.item.setAttribute("aria-busy", "true");
    try {
      const data = await api(route(rid));
      if (token !== state.sourceRead || !state.matches.includes(entry)) return;
      if (data.recording.id !== rid || data.recording.status !== "completed" ||
          !data.segments.some(line => line.id === hit.segment_id && line.text === hit.text)) {
        throw new Error("녹음이 바뀌었어요. 다시 검색해 주세요.");
      }
      state.epoch++;
      resetPlayer();
      state.selected = rid;
      state.detail = data;
      remember(rid);
      heading(data.recording);
      drawTranscript(data.segments);
      loadAudio(data);
      renderMarkers();
      drawLibrary();
      byId("announce").textContent = data.recording.filename + " 원음으로 전환했어요.";
    } catch (err) {
      if (token === state.sourceRead) showError(err);
      return;
    } finally { entry.item.removeAttribute("aria-busy"); }
  }
  if (action === "loop") {
    repeatEntry = entry;
    entry.loop.setAttribute("aria-pressed", "true");
    entry.loop.title = "반복 끄기";
    entry.item.classList.add("repeating");
  }
  activeMatch = hit;
  if (action === "text") {
    pause();
    moveTo(hit.start);
    selectPanel("transcript", true);
    scrollTranscript(segmentRows.get(hit.segment_id));
  } else {
    moveTo(hit.playback_start, true);
    if (repeatEntry && repeatFrame === null && !audio.paused) tickLoop();
  }
}
function playBookmark(id, line) {
  if (state.selected !== id || !state.detail) return openJob(id, {line});
  const row = segmentRows.get(line.id);
  if (!row) return toast("해당 발언을 찾지 못했어요.");
  state.sourceRead++;
  stopLoop();
  activeMatch = null;
  moveTo(line.start, true);
  selectPanel("transcript", true);
  scrollTranscript(row);
}
function quote(hit) {
  const body = dom("p", "match-body");
  // A correction can contain both the original and the proposed new time.
  let offset = 0;
  for (const cue of hit.cues || [hit.cue]) {
    if (!cue) continue;
    const start = hit.text.indexOf(cue, offset);
    if (start < 0) continue;
    body.append(hit.text.slice(offset, start), dom("mark", null, cue));
    offset = start + cue.length;
  }
  body.append(hit.text.slice(offset));
  return body;
}
function drawMatch(hit, index, rid = state.selected, filename = "", schedule = false) {
  const item = dom("li", "match");
  const header = dom("div", "match-top");
  const button = dom("button", "button listen");
  const loop = dom("button", "match-tool");
  loop.append(icon("loop"), "반복");
  loop.title = "이 발언 반복";
  loop.setAttribute("aria-pressed", "false");
  const view = dom("button", "match-tool");
  view.append(icon("note"), "받아쓰기");
  const entry = {hit, item, button, loop, rid, contextButtons: []};
  button.onclick = () => listen(entry);
  loop.onclick = () => listen(entry, "loop");
  view.onclick = () => listen(entry, "text");
  const heading = schedule ? "일정 후보 " + (index + 1)
    : (index ? "관련 발언 " + (index + 1) : "가장 가까운 발언");
  const title = dom("h3", null, filename || heading);
  title.title = title.textContent;
  header.append(title, button, notebook.bookmark(rid, hit.segment_id));
  const footer = dom("div", "match-bottom");
  footer.append(dom("span", "interval", clock(hit.start) + " – " + clock(hit.end)), loop, view);
  if (filename) {
    const expand = dom("button", "match-tool more", "더 찾기");
    expand.title = schedule ? "이 녹음의 일정 후보 전체 보기" : "이 녹음만 열어서 같은 질문으로 최대 3개 찾기";
    expand.onclick = () => {
      if (rid === state.selected) applyScope([]);
      else openJob(rid, {ids: [], query: question.value});
    };
    footer.append(expand);
  }
  item.append(header);
  if (hit.schedule_label) item.append(dom("span", "schedule-label", hit.schedule_label));
  item.append(quote(hit), footer);
  const context = dom("div", "context");
  const nearby = Array.isArray(hit.nearby) ? hit.nearby : [];
  for (const line of nearby) {
    const row = dom("button", "context-line");
    const direction = line.segment_id < hit.segment_id ? "앞" : "뒤";
    const timing = dom("span", "context-time", direction + "  " + clock(line.start));
    const words = dom("span");
    if (line.label) words.append(dom("strong", null, line.label));
    words.append(line.text);
    row.type = "button";
    const symbol = icon("play");
    const label = direction + " 발언 " + clock(line.start);
    entry.contextButtons.push({line, row, symbol, label});
    row.append(symbol, timing, words);
    row.onclick = () => listen(entry, "context", line);
    context.append(row);
  }
  if (!nearby.length) for (const [text, label] of [[hit.context_before, "앞 발언"], [hit.context_after, "뒤 발언"]]) {
    if (!text) continue;
    const row = dom("p");
    row.append(dom("strong", null, label), dom("span", null, text));
    context.append(row);
  }
  if (context.childElementCount) {
    const toggle = dom("button", "context-button");
    context.id = "context-" + index;
    context.hidden = !schedule;
    toggle.setAttribute("aria-controls", context.id);
    toggle.setAttribute("aria-expanded", String(!context.hidden));
    toggle.append("앞뒤 발언", icon("arrow"));
    toggle.onclick = () => {
      context.hidden = !context.hidden;
      toggle.setAttribute("aria-expanded", String(!context.hidden));
    };
    footer.append(toggle);
    item.append(context);
  }
  byId("matches").append(item);
  return entry;
}
function drawMiss(group, hint, schedule) {
  const item = dom("li", "match miss");
  item.append(dom("h3", null, group.filename || jobById(group.recording_id)?.filename || "확인할 수 없는 녹음"));
  const unavailable = group.status === "unavailable";
  item.append(dom("p", null, unavailable ? "녹음을 열 수 없어요. 보관함을 새로고침해 주세요." :
    schedule ? "일정 단서를 찾지 못했어요. 전체 받아쓰기에서 날짜와 시간을 확인해 보세요." :
    hint ? "관련 발언에서 " + hint + " 정보를 확인하지 못했어요." : "이 질문을 뒷받침할 발언을 찾지 못했어요."));
  byId("matches").append(item);
}
function resultNote(title, description) {
  state.matches = [];
  activeMatch = null;
  byId("matches").replaceChildren();
  byId("markers").replaceChildren();
  byId("match-count").textContent = "";
  byId("search-info").textContent = "";
  byId("schedule-note").hidden = true;
  byId("schedule-filters").hidden = true;
  byId("result-note").hidden = !title;
  byId("result-title").textContent = title;
  byId("result-description").textContent = description;
}
function searching(busy) {
  byId("schedule").disabled = busy || state.busy;
  byId("search").disabled = busy;
  byId("search").textContent = busy ? "검색 중" : "검색";
  byId("results").setAttribute("aria-busy", String(busy));
}
function resetSearch() {
  state.searchRead++;
  state.sourceRead++;
  state.lastSearch = null;
  stopLoop();
  searching(false);
  question.value = "";
  byId("clear").hidden = true;
  byId("ask-examples").hidden = false;
  selectPanel("results");
  resultNote(comparing() ? "같은 질문으로 녹음들을 비교해 보세요" : "궁금한 내용을 질문해 보세요",
    comparing() ? "각 녹음에서 가장 가까운 발언을 하나씩 보여드려요." : "일반 질문은 최대 3개, 일정 모아보기는 시간순으로 모든 일정 후보를 보여드려요.");
}
question.oninput = () => {
  byId("clear").hidden = !question.value;
  if (!question.value) resetSearch();
  else if (byId("search").disabled || state.lastSearch) {
    state.searchRead++;
    state.sourceRead++;
    state.lastSearch = null;
    stopLoop();
    searching(false);
    resultNote("질문이 바뀌었어요", "새 질문으로 검색해 보세요.");
  }
};
byId("clear").onclick = () => { resetSearch(); question.focus(); };
byId("search-form").onsubmit = async event => {
  event.preventDefault();
  const query = question.value.trim();
  if (!query || !state.detail) { question.focus(); return; }
  const read = ++state.searchRead;
  const multi = comparing();
  state.sourceRead++;
  state.lastSearch = null;
  stopLoop();
  pause();
  hideError();
  selectPanel("results");
  byId("ask-examples").hidden = true;
  searching(true);
  resultNote("관련 발언을 찾고 있어요", "");
  try {
    const payload = {question: query};
    if (multi) payload.recording_ids = state.scope;
    const data = await api(multi ? "/compare" : route(state.selected) + "/search", {
      method: "POST", headers: {"Content-Type": "application/json"},
      body: JSON.stringify(payload),
    });
    if (read !== state.searchRead) return;
    resultNote("", "");
    const schedule = data.search_mode === "schedule";
    if (schedule && (multi || data.matches.length)) {
      const note = byId("schedule-note");
      note.hidden = false;
      note.textContent = (multi
        ? "녹음마다 첫 일정 후보를 표시해요. 더 찾기를 누르면 한 녹음의 일정을 모두 볼 수 있어요."
        : "녹음 순서로 보여드려요. 앞뒤 발언을 눌러 들을 수 있어요.") +
        " 날짜나 취소 여부가 틀릴 수 있으니 원음으로 확인하세요.";
    }
    if (multi) {
      data.groups.forEach((g, i) => {
        if (g.matches.length) state.matches.push(drawMatch(g.matches[0], i, g.recording_id, g.filename, schedule));
        else drawMiss(g, data.expected_unit, schedule);
      });
    } else if (data.matches.length) {
      const matches = schedule ? data.matches : data.matches.slice(0, 3);
      state.matches = matches.map((hit, i) => drawMatch(hit, i, state.selected, "", schedule));
    } else if (schedule) {
      resultNote("일정 단서를 찾지 못했어요", "자동으로 인식되지 않은 일정도 있을 수 있어요. 전체 받아쓰기에서 날짜와 시간을 확인해 보세요.");
    } else {
      resultNote("관련 발언을 찾지 못했어요", data.expected_unit ?
        "가까운 발언에 " + data.expected_unit + " 정보가 있는지 확인하기 어려워요. 전체 받아쓰기도 살펴보세요." :
        "질문을 다르게 표현하거나 전체 받아쓰기에서 원음을 확인해 보세요.");
    }
    if (schedule) {
      byId("schedule-filters").hidden = false;
      for (const kind of Object.keys(scheduleFilters)) {
        byId("filter-" + kind).setAttribute("aria-pressed", String(kind === (data.schedule_kind || "all")));
      }
    }
    const count = multi ? data.groups.length : 1;
    const hits = state.matches.length;
    state.lastSearch = {count, hits, id: data.request_id, ms: data.latency_ms};
    renderMarkers();
    notebook.refresh();
    syncMatches();
    byId("announce").textContent = (multi ? count + "개 녹음 중 " : "") +
      (hits ? (schedule ? "일정 후보 " : "관련 발언 ") + hits + "개를 찾았어요. " + state.matches[0].hit.text :
        schedule ? "일정 단서를 찾지 못했어요." : "관련 발언을 찾지 못했어요.");
    byId("match-count").textContent = multi ? hits + "/" + count : String(hits);
    byId("search-info").textContent = elapsed(data.latency_ms);
  } catch (err) {
    if (read !== state.searchRead) return;
    resultNote("검색을 마치지 못했어요", "잠시 후 다시 검색해 주세요.");
    showError(err);
  } finally {
    if (read === state.searchRead) searching(false);
  }
};

for (const btn of document.querySelectorAll("[data-pick]")) {
  btn.onclick = async () => {
    if (state.busy || !state.ready) return;
    const which = btn.dataset.pick;
    setBusy(true);
    try {
      const r = await fetch("/static/" + which + ".wav", {cache:"no-store",mode:"same-origin"});
      if (!r.ok) throw new Error("예시 녹음을 불러오지 못했어요.");
      const blob = await r.blob();
      const name = which === "calendar" ? "일정이 바뀐 통화.wav" : "전시 준비 회의.wav";
      setBusy(false);
      await upload([new File([blob], name, {type:"audio/wav"})]);
    } catch (e) { setBusy(false); showError(e); }
  };
}
byId("room-exit").onclick = async () => {
  try {
    const r=await fetch("/room/exit", {method:"POST", mode:"same-origin",cache:"no-store"});
    if(!r.ok && r.status!==401) throw new Error();
    remember(null); window.location.replace("/");
  } catch { showError(new Error("로그아웃을 확인하지 못했어요. 네트워크를 확인한 뒤 다시 시도해 주세요.")); }
};
notebook.init();
setBusy(false);
checkHealth();
