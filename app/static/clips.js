"use strict";

// Store pointers, never text, questions, filenames, URLs or audio. Revalidate
// against a new detail response before display/export, including on re-upload.
const notebook = (() => {
  const storageKey = "oto.clips.v1";
  const limit = 30;
  let refs = [];
  let opened = [];
  // A review may itself contain private speech. Keep it only in this document.
  const notes = new Map();
  let revision = 0;
  try {
    const raw = JSON.parse(sessionStorage.getItem(storageKey) || "[]");
    if (Array.isArray(raw)) refs = raw.filter(p => p && /^[0-9a-f]{32}$/.test(p.id) &&
      Number.isInteger(p.line) && p.line >= 0 && typeof p.created === "string").slice(0, limit);
  } catch { /* Session storage may be disabled by the browser. */ }

  const key = (id, line) => id + "." + line;
  const idOf = ref => key(ref.id, ref.line);
  function refresh() {
    try {
      if (refs.length) sessionStorage.setItem(storageKey, JSON.stringify(refs));
      else sessionStorage.removeItem(storageKey);
    } catch { /* In-memory only. */ }
    byId("clip-count").textContent = String(refs.length);
    byId("clips-mini").classList.toggle("has-clips", Boolean(refs.length));
    const kept = new Set(refs.map(idOf));
    for (const k of notes.keys()) if (!kept.has(k)) notes.delete(k);
    for (const b of document.querySelectorAll("[data-clip]")) {
      const saved = kept.has(b.dataset.clip);
      b.setAttribute("aria-pressed", String(saved));
      b.title = saved ? "발언 모음에서 빼기" : "발언 모음에 추가";
      b.setAttribute("aria-label", b.title);
    }
  }
  function bookmark(id, line) {
    const button = dom("button", "icon-button bookmark");
    const token = button.dataset.clip = key(id, line);
    button.append(icon("bookmark"));
    button.onclick = () => {
      if (refs.some(ref => idOf(ref) === token)) {
        refs = refs.filter(ref => idOf(ref) !== token);
        toast("발언 모음에서 뺐어요.");
      } else {
        if (refs.length >= limit) return toast("한 탭에서 발언을 30개까지 모을 수 있어요.");
        const job = state.jobs.find(j => j.id === id);
        if (!job || job.status !== "completed") return toast("보관함을 새로고침해 주세요.");
        refs.push({id, line, created: job.created_at});
        toast("발언 모음에 담았어요.");
      }
      refresh();
    };
    return button;
  }
  function prune(jobs) {
    refs = refs.filter(ref => jobs.some(j => j.id === ref.id && j.created_at === ref.created));
    refresh();
  }
  async function resolve() {
    const verified = new Map();
    for (const id of new Set(refs.map(r => r.id))) {
      try {
        const d = await api(route(id));
        if (d.recording.id !== id || d.recording.status !== "completed") continue;
        for (const ref of refs.filter(r => r.id === id && r.created === d.recording.created_at)) {
          const line = d.segments.find(x => x.id === ref.line);
          if (line) verified.set(idOf(ref), {ref, line, job: d.recording});
        }
      } catch (err) {
        if (err.status !== 404) throw err;
      }
    }
    return refs.map(r => verified.get(idOf(r))).filter(Boolean);
  }
  function render() {
    const list = byId("clip-list");
    list.replaceChildren();
    for (const {ref, line, job} of opened) {
      const row = dom("li");
      const play = dom("button", "clip-play");
      const label = dom("span", "clip-title");
      label.append(icon("play"), dom("strong", null, clock(line.start)), dom("span", null, job.filename));
      play.append(label, dom("span", "clip-body", line.text));
      play.onclick = () => {
        byId("clips").close();
        playBookmark(job.id, line);
      };
      const remove = dom("button", "icon-button");
      remove.title = "발언 모음에서 빼기";
      remove.setAttribute("aria-label", remove.title);
      remove.append(icon("close"));
      remove.onclick = () => {
        refs = refs.filter(r => idOf(r) !== idOf(ref));
        opened = opened.filter(x => idOf(x.ref) !== idOf(ref));
        refresh();
        render();
        (list.querySelector("button") || byId("clips").querySelector("button")).focus();
      };
      const key = idOf(ref);
      const editor = dom("div", "review");
      const marked = dom("label");
      const checked = dom("input");
      checked.type = "checkbox";
      checked.checked = notes.get(key)?.checked || false;
      marked.append(checked, "원음 확인함");
      const note = dom("textarea");
      note.placeholder = "메모나 들은 내용을 따로 남기세요";
      note.setAttribute("aria-label", job.filename + " " + clock(line.start) + " 확인 메모");
      note.value = notes.get(key)?.text || "";
      note.rows = 1;
      note.maxLength = 300;
      note.autocomplete = "off";
      function save() {
        notes.set(key, { checked: checked.checked, text: note.value });
        countChecked();
      }
      checked.onchange = note.oninput = save;
      editor.append(marked, note);
      row.append(play, remove, editor);
      list.append(row);
    }
    if (!opened.length) list.append(dom("li", "empty-clips", "검색 결과나 받아쓰기 옆의 책갈피를 누르면 여기에 모여요."));
    countChecked();
    byId("download-clips").disabled = !opened.length;
  }
  function countChecked() {
    const checked = opened.filter(({ref}) => notes.get(idOf(ref))?.checked).length;
    byId("clip-info").textContent = "원음 확인 " + checked + " / " + opened.length;
  }
  async function show() {
    drawer(false, false);
    const dlg = byId("clips");
    const token = ++revision;
    state.sourceRead++;
    stopLoop();
    pause();
    byId("clip-list").replaceChildren(dom("li", "empty-clips", "저장한 발언을 확인하고 있어요."));
    byId("download-clips").disabled = true;
    byId("clip-info").textContent = "";
    dlg.showModal();
    try {
      const data = await resolve();
      if (!dlg.open || token !== revision) return;
      opened = data;
      refs = data.map(d => d.ref);
      refresh();
      render();
    } catch {
      if (token === revision) byId("clip-list").replaceChildren(
        dom("li", "empty-clips", "녹음을 확인할 수 없어요. 잠시 후 다시 열어 주세요."));
    }
  }
  const stamp = n => clock(n) + "." + String(Math.floor((n + .00001) * 1000) % 1000).padStart(3, "0");
  async function download() {
    const token = ++revision;
    const btn = byId("download-clips");
    btn.disabled = true;
    try {
      const data = await resolve();
      if (token !== revision || !byId("clips").open) return;
      if (data.length !== opened.length || data.some((d, i) => idOf(d.ref) !== idOf(opened[i].ref))) {
        opened = data;
        refs = data.map(d => d.ref);
        refresh();
        render();
        byId("clip-info").textContent = "만료된 발언을 뺐어요.";
        return;
      }
      if (!data.length) return;
      const rows = data.map(({ref, job, line}, i) => {
        const note = notes.get(idOf(ref));
        const text = note?.text.trim();
        return [
          (i + 1) + ". " + job.filename.replace(/[\r\n]/g, " "),
          stamp(line.start) + " – " + stamp(line.end),
          "자동 받아쓰기  " + line.text,
          note?.checked ? "원음 확인함 (사용자 표시)" : "원음 확인 전",
          ...(text ? ["내 메모  " + text.replace(/\r?\n/g, "\r\n          ")] : [])
        ].join("\r\n");
      });
      const note = "\uFEFF오토 · 발언 모음\r\n자동 받아쓰기이므로 원음과 대조해 주세요.\r\n\r\n" + rows.join("\r\n\r\n") + "\r\n";
      const href = URL.createObjectURL(new Blob([note], {type:"text/plain;charset=utf-8"}));
      const link = document.createElement("a");
      link.href = href;
      link.download = "오토_발언모음.txt";
      document.body.append(link);
      link.click();
      link.remove();
      setTimeout(() => URL.revokeObjectURL(href), 20000);
      byId("clip-info").textContent = data.length + "개 · 다운로드 요청";
    } catch { byId("clip-info").textContent = "연결을 확인해 주세요."; }
    finally { if (token === revision) btn.disabled = !opened.length; }
  }
  function init() {
    byId("open-clips").onclick = byId("clips-mini").onclick = show;
    byId("download-clips").onclick = download;
    byId("clips").onclose = () => {
      revision++;
      opened = [];
      byId("clip-list").replaceChildren();
    };
    refresh();
  }
  return {init, bookmark, refresh, prune};
})();
