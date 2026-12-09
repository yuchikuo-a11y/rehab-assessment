"use strict";
/* 傳統整復士評量系統前端：老師頁（index.html）與學生頁（exam.html）共用。
 * 所有使用者內容都透過 textContent 放入畫面，避免 XSS。 */

const PAGE = document.body.dataset.page;
const TOKEN_KEY = PAGE === "teacher" ? "rehab_teacher_token" : "rehab_student_token";
const TYPE_LABEL = { single: "單選", multiple: "複選", true_false: "是非", short_answer: "簡答" };
const DIFF_LABEL = { 1: "易", 2: "中", 3: "難" };
const STATUS_LABEL = { in_progress: "作答中", submitted: "待覆核", expired: "待覆核", graded: "已評分" };
const EXAM_STATUS = { draft: "草稿", published: "已發布", closed: "已結束" };

// ---------- 共用工具 ----------
const $ = (sel, root = document) => root.querySelector(sel);

function el(tag, attrs = {}, ...children) {
  const node = document.createElement(tag);
  for (const [k, v] of Object.entries(attrs || {})) {
    if (v === undefined || v === null || v === false) continue;
    if (k === "class") node.className = v;
    else if (k.startsWith("on")) node.addEventListener(k.slice(2), v);
    else if (k === "dataset") Object.assign(node.dataset, v);
    else if (v === true) node.setAttribute(k, "");
    else node.setAttribute(k, v);
  }
  for (const c of children.flat()) {
    if (c === null || c === undefined || c === false) continue;
    node.append(c instanceof Node ? c : document.createTextNode(String(c)));
  }
  return node;
}

function msg(target, text, kind = "error") {
  const box = typeof target === "string" ? $(target) : target;
  box.replaceChildren(text ? el("div", { class: `msg ${kind}` }, text) : "");
}

class ApiError extends Error {
  constructor(status, detail) {
    super(typeof detail === "string" ? detail : (detail?.message || JSON.stringify(detail)));
    this.status = status;
    this.detail = detail;
  }
}

async function api(path, { method = "GET", body, form, raw } = {}) {
  const headers = {};
  const token = sessionStorage.getItem(TOKEN_KEY);
  if (token) headers.Authorization = `Bearer ${token}`;
  let payload;
  if (form) payload = form;
  else if (body !== undefined) { headers["Content-Type"] = "application/json"; payload = JSON.stringify(body); }
  const res = await fetch(path, { method, headers, body: payload });
  if (res.status === 401 && !path.startsWith("/api/auth/")) { logout(); throw new ApiError(401, "登入已過期，請重新登入"); }
  if (raw) { if (!res.ok) throw new ApiError(res.status, await res.text()); return res; }
  if (res.status === 204) return null;
  const data = await res.json().catch(() => null);
  if (!res.ok) {
    let detail = data?.detail ?? res.statusText;
    if (Array.isArray(detail)) detail = detail.map(d => d.msg.replace(/^Value error, /, "")).join("\n");
    throw new ApiError(res.status, detail);
  }
  return data;
}

// 伺服器時間為 UTC；沒有時區標記的字串補上 Z
function parseTime(s) { return s ? new Date(/[zZ]|[+-]\d\d:\d\d$/.test(s) ? s : s + "Z") : null; }
function fmtTime(s) {
  const d = parseTime(s);
  return d ? d.toLocaleString("zh-TW", { hour12: false, month: "2-digit", day: "2-digit", hour: "2-digit", minute: "2-digit" }) : "—";
}
function toLocalInput(d) {
  const p = n => String(n).padStart(2, "0");
  return `${d.getFullYear()}-${p(d.getMonth() + 1)}-${p(d.getDate())}T${p(d.getHours())}:${p(d.getMinutes())}`;
}
const pct = v => (v === null || v === undefined ? "—" : `${Math.round(v * 100)}%`);
const num = v => (v === null || v === undefined ? "—" : String(Math.round(v * 100) / 100));

function meter(rate) {
  return el("span", {}, el("span", { class: "meter" }, el("span", { style: `width:${Math.round((rate || 0) * 100)}%` })), " ", pct(rate));
}

function download(res, fallbackName) {
  return res.blob().then(blob => {
    const name = /filename="([^"]+)"/.exec(res.headers.get("Content-Disposition") || "")?.[1] || fallbackName;
    const a = el("a", { href: URL.createObjectURL(blob), download: name });
    document.body.append(a); a.click(); a.remove();
  });
}

function logout() {
  sessionStorage.removeItem(TOKEN_KEY);
  location.reload();
}

async function initAuth(loginPath, onReady) {
  $("#logout").addEventListener("click", logout);
  $("#login-form").addEventListener("submit", async e => {
    e.preventDefault();
    const data = Object.fromEntries(new FormData(e.target));
    try {
      const r = await api(loginPath, { method: "POST", body: data });
      sessionStorage.setItem(TOKEN_KEY, r.token);
      start();
    } catch (err) { msg("#login-msg", err.message); }
  });
  async function start() {
    try {
      const me = await api("/api/auth/me");
      if ((PAGE === "teacher") !== (me.role === "teacher")) { sessionStorage.removeItem(TOKEN_KEY); return; }
      $("#login").classList.add("hidden");
      $("#who").textContent = me.student_no ? `${me.student_no} ${me.name}` : me.name;
      $("#logout").classList.remove("hidden");
      onReady(me);
    } catch { /* 尚未登入 */ }
  }
  if (sessionStorage.getItem(TOKEN_KEY)) start();
}

// =====================================================================
//                               老師頁
// =====================================================================
const T = { units: [], classes: [], exams: [], importFile: null };

function initTeacher() {
  initAuth("/api/auth/teacher", async () => {
    $("#tabs").classList.remove("hidden");
    document.querySelectorAll("#tabs button").forEach(b => b.addEventListener("click", () => showTab(b.dataset.tab)));
    bindPassword(); bindBank(); bindQuestionImport(); bindStudents(); bindExams(); bindGrading(); bindStats();
    await Promise.all([loadUnits(), loadClasses(), loadExams()]);
    showTab("bank");
  });
}

function showTab(name) {
  document.querySelectorAll("#tabs button").forEach(b => b.classList.toggle("active", b.dataset.tab === name));
  document.querySelectorAll(".tab").forEach(s => s.classList.toggle("hidden", s.id !== `tab-${name}`));
  ({ bank: loadQuestions, students: loadStudents, exams: loadExams, grading: loadGrading, stats: loadStats })[name]?.();
}

function fillSelect(select, items, { value = "id", label, blank } = {}) {
  const keep = select.value;
  select.replaceChildren(...(blank ? [el("option", { value: "" }, blank)] : []),
    ...items.map(i => el("option", { value: i[value] }, label(i))));
  if ([...select.options].some(o => o.value === keep)) select.value = keep;
}

// ---------- 題庫 ----------
function bindBank() {
  $("#unit-form").addEventListener("submit", async e => {
    e.preventDefault();
    const f = e.target;
    try {
      await api("/api/units", { method: "POST", body: { name: f.name.value, sort_order: +f.sort_order.value || 0 } });
      f.reset(); loadUnits();
    } catch (err) { alert(err.message); }
  });
  const form = $("#q-form");
  form.type.addEventListener("change", () => setQuestionType(form.type.value));
  $("#q-add-option").addEventListener("click", () => addOptionRow());
  $("#q-reset").addEventListener("click", () => resetQuestionForm());
  form.addEventListener("submit", saveQuestion);
  for (const id of ["#qf-unit", "#qf-diff", "#qf-type"]) $(id).addEventListener("change", loadQuestions);
  let t; $("#qf-q").addEventListener("input", () => { clearTimeout(t); t = setTimeout(loadQuestions, 300); });
  resetQuestionForm();
}

async function loadUnits() {
  T.units = await api("/api/units");
  const label = u => `${u.name}（${u.question_count} 題）`;
  fillSelect($("#q-form").unit_id, T.units, { label: u => u.name });
  fillSelect($("#qf-unit"), T.units, { label, blank: "全部" });
  document.querySelectorAll("#rules .rule").forEach(r => fillSelect(r.unit, T.units, { label: u => u.name }));
  $("#unit-list").replaceChildren(T.units.length ? el("table", {},
    el("tr", {}, el("th", {}, "單元"), el("th", { class: "num" }, "題數"), el("th", {}, "")),
    T.units.map(u => el("tr", {},
      el("td", {}, u.name), el("td", { class: "num" }, u.question_count),
      el("td", {}, el("button", { class: "small danger", onclick: async () => {
        if (!confirm(`刪除單元「${u.name}」？`)) return;
        try { await api(`/api/units/${u.id}`, { method: "DELETE" }); loadUnits(); } catch (err) { alert(err.message); }
      } }, "刪除")),
    ))) : el("p", { class: "muted" }, "尚無單元，請先新增。"));
}

function setQuestionType(type, keepOptions = false) {
  const isShort = type === "short_answer";
  $("#q-options-wrap").classList.toggle("hidden", isShort);
  $("#q-short-wrap").classList.toggle("hidden", !isShort);
  $("#q-add-option").classList.toggle("hidden", type === "true_false");
  if (keepOptions) return;
  $("#q-options").replaceChildren();
  if (type === "true_false") { addOptionRow("是", false, true); addOptionRow("非", false, true); }
  else if (!isShort) for (let i = 0; i < 4; i++) addOptionRow();
}

function addOptionRow(content = "", correct = false, fixed = false) {
  const multi = $("#q-form").type.value === "multiple";
  const row = el("div", { class: "option-row" },
    el("input", { type: multi ? "checkbox" : "radio", name: "correct", checked: correct, title: "正確答案" }),
    el("input", { type: "text", value: content, readonly: fixed, placeholder: "選項內容" }),
    fixed ? null : el("button", { type: "button", class: "small", onclick: () => row.remove() }, "移除"));
  $("#q-options").append(row);
}

function resetQuestionForm() {
  const f = $("#q-form");
  const unit = f.unit_id.value;
  f.reset();
  f.id.value = "";
  if (unit) f.unit_id.value = unit;
  $("#q-form-title").textContent = "新增題目";
  setQuestionType(f.type.value);
  msg("#q-msg", "");
}

function editQuestion(q) {
  const f = $("#q-form");
  f.id.value = q.id;
  for (const k of ["unit_id", "type", "difficulty", "stem", "reference_answer", "rubric", "explanation", "default_points"]) f[k].value = q[k];
  f.is_active.checked = q.is_active;
  setQuestionType(q.type, true);
  $("#q-options").replaceChildren();
  q.options.forEach(o => addOptionRow(o.content, o.is_correct, q.type === "true_false"));
  $("#q-form-title").textContent = `編輯題目 #${q.id}`;
  f.scrollIntoView({ behavior: "smooth" });
}

async function saveQuestion(e) {
  e.preventDefault();
  const f = e.target;
  const type = f.type.value;
  const options = type === "short_answer" ? [] : [...$("#q-options").children]
    .map(r => ({ content: r.querySelector("input[type=text]").value.trim(), is_correct: r.querySelector("input[name=correct]").checked }))
    .filter(o => o.content);
  const body = {
    unit_id: +f.unit_id.value, type, difficulty: +f.difficulty.value, stem: f.stem.value.trim(), options,
    reference_answer: f.reference_answer.value, rubric: f.rubric.value, explanation: f.explanation.value,
    default_points: +f.default_points.value, is_active: f.is_active.checked,
  };
  try {
    if (f.id.value) await api(`/api/questions/${f.id.value}`, { method: "PUT", body });
    else await api("/api/questions", { method: "POST", body });
    resetQuestionForm();
    msg("#q-msg", "已儲存", "ok");
    loadQuestions(); loadUnits();
  } catch (err) { msg("#q-msg", err.message); }
}

async function loadQuestions() {
  if (!T.units) return;
  const p = new URLSearchParams();
  if ($("#qf-unit").value) p.set("unit_id", $("#qf-unit").value);
  if ($("#qf-diff").value) p.set("difficulty", $("#qf-diff").value);
  if ($("#qf-type").value) p.set("type", $("#qf-type").value);
  if ($("#qf-q").value.trim()) p.set("q", $("#qf-q").value.trim());
  const list = await api(`/api/questions?${p}`);
  const unitName = Object.fromEntries(T.units.map(u => [u.id, u.name]));
  $("#q-list").replaceChildren(list.length ? el("table", {},
    el("tr", {}, el("th", {}, "#"), el("th", {}, "單元"), el("th", {}, "題型"), el("th", {}, "難度"),
      el("th", {}, "題幹"), el("th", { class: "num" }, "配分"), el("th", {}, "")),
    list.map(q => el("tr", {},
      el("td", {}, q.id), el("td", {}, unitName[q.unit_id] || ""), el("td", {}, TYPE_LABEL[q.type]),
      el("td", {}, DIFF_LABEL[q.difficulty]),
      el("td", {}, q.stem.length > 60 ? q.stem.slice(0, 60) + "…" : q.stem,
        q.is_active ? null : el("span", { class: "badge gray" }, " 停用")),
      el("td", { class: "num" }, q.default_points),
      el("td", {}, el("button", { class: "small", onclick: () => editQuestion(q) }, "編輯"), " ",
        el("button", { class: "small danger", onclick: async () => {
          if (!confirm("刪除此題？（已組好的試卷不受影響）")) return;
          await api(`/api/questions/${q.id}`, { method: "DELETE" }); loadQuestions(); loadUnits();
        } }, "刪除")),
    ))) : el("p", { class: "muted" }, "沒有符合條件的題目。"));
}

// ---------- 修改密碼 ----------
function bindPassword() {
  const panel = $("#password-panel"), form = $("#password-form");
  $("#open-password").classList.remove("hidden");
  $("#open-password").addEventListener("click", () => {
    form.reset(); msg("#password-msg", ""); panel.classList.remove("hidden"); form.current_password.focus();
  });
  $("#close-password").addEventListener("click", () => panel.classList.add("hidden"));
  form.addEventListener("submit", async e => {
    e.preventDefault();
    if (form.new_password.value !== form.confirm.value) { msg("#password-msg", "兩次輸入的新密碼不同"); return; }
    try {
      await api("/api/auth/teacher/password", { method: "POST",
        body: { current_password: form.current_password.value, new_password: form.new_password.value } });
      form.reset();
      msg("#password-msg", "密碼已更新，下次登入請使用新密碼。", "ok");
      setTimeout(() => panel.classList.add("hidden"), 2500);
    } catch (err) { msg("#password-msg", err.message); }
  });
}

// ---------- 題庫匯入 ----------
const ACTION_LABEL = { create: "新增", duplicate: "題庫已有，略過", duplicate_in_file: "檔案內重複，略過" };

function bindQuestionImport() {
  $("#qi-template").addEventListener("click", async () => download(await api("/api/questions/import/template", { raw: true }), "question_template.csv"));
  $("#qi-export").addEventListener("click", async () => {
    const unit = $("#qf-unit").value;
    download(await api(`/api/questions/export.csv${unit ? `?unit_id=${unit}` : ""}`, { raw: true }), "questions.csv");
  });
  $("#qi-file").addEventListener("change", () => { $("#qi-commit").disabled = true; $("#qi-result").replaceChildren(); });
  $("#qi-preview").addEventListener("click", previewQuestionImport);
  $("#qi-commit").addEventListener("click", commitQuestionImport);
}

function questionImportForm() {
  const file = $("#qi-file").files[0];
  if (!file) { alert("請先選擇 CSV 檔"); return null; }
  const fd = new FormData(); fd.append("file", file); return fd;
}

function rowErrors(errors) {
  return errors.map(e => `第 ${e.row} 列：${e.message}`).join("\n");
}

async function previewQuestionImport() {
  const fd = questionImportForm(); if (!fd) return;
  try {
    const r = await api("/api/questions/import/preview", { method: "POST", form: fd });
    const parts = [el("p", {}, `可新增 ${r.create_count} 題`, r.duplicate_count ? `，重複略過 ${r.duplicate_count} 題` : "", "。",
      r.new_units.length ? `將自動建立單元：${r.new_units.join("、")}。` : "")];
    if (r.errors.length) parts.push(el("div", { class: "msg error" }, `有 ${r.errors.length} 列錯誤，請修正檔案後重新預覽：\n${rowErrors(r.errors)}`));
    parts.push(el("table", {}, el("tr", {}, el("th", {}, "列"), el("th", {}, "單元"), el("th", {}, "題型"), el("th", {}, "難度"),
      el("th", {}, "題幹"), el("th", {}, "動作")),
      r.rows.slice(0, 300).map(x => el("tr", {}, el("td", {}, x.row), el("td", {}, x.unit_name), el("td", {}, TYPE_LABEL[x.type]),
        el("td", {}, DIFF_LABEL[x.difficulty]), el("td", {}, x.stem),
        el("td", {}, el("span", { class: `badge ${x.action === "create" ? "" : "gray"}` }, ACTION_LABEL[x.action]))))));
    $("#qi-result").replaceChildren(...parts);
    $("#qi-commit").disabled = r.errors.length > 0 || r.create_count === 0;
  } catch (err) { msg("#qi-result", err.message); }
}

async function commitQuestionImport() {
  const fd = questionImportForm(); if (!fd) return;
  try {
    const r = await api("/api/questions/import/commit", { method: "POST", form: fd });
    msg("#qi-result", `匯入完成：新增 ${r.created} 題${r.skipped ? `，略過重複 ${r.skipped} 題` : ""}` +
      (r.new_units.length ? `；新建單元：${r.new_units.join("、")}` : "") + "。", "ok");
    $("#qi-commit").disabled = true;
    await loadUnits(); loadQuestions();
  } catch (err) {
    const d = err.detail;
    msg("#qi-result", d?.errors ? `${d.message}\n${rowErrors(d.errors)}` : err.message);
  }
}

// ---------- 班級與學生 ----------
function bindStudents() {
  $("#class-form").addEventListener("submit", async e => {
    e.preventDefault();
    try {
      const c = await api("/api/classes", { method: "POST", body: Object.fromEntries(new FormData(e.target)) });
      e.target.reset(); await loadClasses(); $("#class-select").value = c.id; loadStudents();
    } catch (err) { alert(err.message); }
  });
  $("#class-select").addEventListener("change", () => { loadStudents(); clearImport(); });
  $("#csv-file").addEventListener("change", clearImport);
  $("#csv-preview").addEventListener("click", previewImport);
  $("#csv-commit").addEventListener("click", commitImport);
  $("#reset-codes").addEventListener("click", async () => {
    const id = $("#class-select").value;
    if (!id || !confirm("全班舊的登入代碼會立即失效，確定重新產生？")) return;
    const res = await api(`/api/classes/${id}/reset-codes`, { method: "POST", raw: true });
    download(res, "codes.csv");
  });
}

async function loadClasses() {
  T.classes = await api("/api/classes");
  const label = c => `${c.school_year ? c.school_year + " " : ""}${c.name}（${c.student_count} 人）`;
  fillSelect($("#class-select"), T.classes, { label });
  fillSelect($("#exam-form").class_id, T.classes, { label });
}

async function loadStudents() {
  const id = $("#class-select").value;
  if (!id) { $("#student-list").replaceChildren(el("p", { class: "muted" }, "請先新增班級。")); return; }
  const list = await api(`/api/classes/${id}/students`);
  $("#student-list").replaceChildren(list.length ? el("table", {},
    el("tr", {}, el("th", {}, "學號"), el("th", {}, "姓名"), el("th", {}, "")),
    list.map(s => el("tr", {},
      el("td", {}, s.student_no),
      el("td", {}, s.name, s.locked_seconds ? el("span", { class: "badge warn", title: "登入錯誤次數過多", style: "margin-left:.4rem" },
        `已鎖定 ${Math.ceil(s.locked_seconds / 60)} 分`) : null),
      el("td", {},
        s.locked_seconds ? el("button", { class: "small primary", onclick: async () => {
          await api(`/api/students/${s.id}/unlock`, { method: "POST" }); loadStudents();
        } }, "解除鎖定") : null, s.locked_seconds ? " " : null,
        el("button", { class: "small", onclick: () => setStudentCode(s) }, "設定代碼"), " ",
        el("button", { class: "small", onclick: () => showStudentHistory(s) }, "歷次成績"), " ",
        el("button", { class: "small danger", onclick: async () => {
          if (!confirm(`移除 ${s.name}？有作答紀錄者只會停用。`)) return;
          await api(`/api/students/${s.id}`, { method: "DELETE" }); loadStudents(); loadClasses();
        } }, "移除")),
    ))) : el("p", { class: "muted" }, "此班級尚無學生。"));
}

async function setStudentCode(s) {
  const input = prompt(`設定 ${s.student_no} ${s.name} 的登入代碼\n\n` +
    "輸入 6–32 碼英文字母或數字（不分大小寫）；留空按確定則由系統隨機產生。\n舊代碼會立即失效。", "");
  if (input === null) return;  // 按取消
  try {
    const r = await api(`/api/students/${s.id}/reset-code`, { method: "POST", body: { access_code: input.trim() || null } });
    alert(`${r.student_no} ${r.name} 的新登入代碼：${r.access_code}\n\n系統只存加密後的代碼，之後無法再查看，請記下或告知學生。`);
    loadStudents();
  } catch (err) { alert(err.message); }
}

async function showStudentHistory(s) {
  const h = await api(`/api/stats/students/${s.id}`);
  const lines = h.history.map(x => `${x.title}：${x.score === null ? STATUS_LABEL[x.status] : `${x.score} / ${x.total_points}（${x.percent}%）`}`);
  alert(`${h.student_no} ${h.name}\n\n${lines.join("\n") || "尚無作答紀錄"}`);
}

function clearImport() { $("#csv-commit").disabled = true; $("#csv-result").replaceChildren(); }

function csvForm() {
  const file = $("#csv-file").files[0];
  if (!file) { alert("請先選擇 CSV 檔"); return null; }
  const fd = new FormData(); fd.append("file", file); return fd;
}

async function previewImport() {
  const id = $("#class-select").value, fd = csvForm();
  if (!id || !fd) return;
  try {
    const r = await api(`/api/classes/${id}/import/preview`, { method: "POST", form: fd });
    const parts = [el("p", {}, `可匯入 ${r.valid_rows.length} 筆：新增 ${r.new_count}、更新 ${r.update_count}。`)];
    if (r.errors.length) {
      parts.push(el("div", { class: "msg error" }, `有 ${r.errors.length} 列錯誤，請修正檔案後重新預覽：\n` +
        r.errors.map(e => `第 ${e.row} 列：${e.message}`).join("\n")));
    }
    parts.push(el("table", {}, el("tr", {}, el("th", {}, "列"), el("th", {}, "學號"), el("th", {}, "姓名"), el("th", {}, "動作"), el("th", {}, "登入代碼")),
      r.valid_rows.slice(0, 200).map(v => el("tr", {}, el("td", {}, v.row), el("td", {}, v.student_no), el("td", {}, v.name),
        el("td", {}, v.action === "create" ? "新增" : "更新"),
        el("td", {}, v.has_code ? "使用檔案中的代碼" : (v.action === "create" ? "系統產生" : "沿用原代碼"))))));
    $("#csv-result").replaceChildren(...parts);
    $("#csv-commit").disabled = r.errors.length > 0 || r.valid_rows.length === 0;
  } catch (err) { msg("#csv-result", err.message); }
}

async function commitImport() {
  const id = $("#class-select").value, fd = csvForm();
  if (!id || !fd) return;
  try {
    const r = await api(`/api/classes/${id}/import/commit`, { method: "POST", form: fd });
    const parts = [el("div", { class: "msg ok" }, `匯入完成：新增 ${r.created}、更新 ${r.updated}。`)];
    if (r.credentials.length) {
      const csv = "\ufeff學號,姓名,登入代碼\n" + r.credentials.map(c => `${c.student_no},${c.name},${c.access_code}`).join("\n");
      const url = URL.createObjectURL(new Blob([csv], { type: "text/csv" }));
      parts.push(el("p", {}, el("strong", {}, `${r.credentials.length} 位學生的登入代碼只會顯示這一次，請立即下載：`), " ",
        el("a", { href: url, download: "login_codes.csv" }, "下載登入代碼 CSV")));
    }
    $("#csv-result").replaceChildren(...parts);
    $("#csv-commit").disabled = true;
    loadStudents(); loadClasses();
  } catch (err) {
    const d = err.detail;
    msg("#csv-result", d?.errors ? `${d.message}\n` + d.errors.map(e => `第 ${e.row} 列：${e.message}`).join("\n") : err.message);
  }
}

// ---------- 組卷 ----------
function bindExams() {
  const f = $("#exam-form");
  const now = new Date(); now.setMinutes(Math.floor(now.getMinutes() / 5) * 5, 0, 0);
  f.opens_at.value = toLocalInput(now);
  f.closes_at.value = toLocalInput(new Date(now.getTime() + 2 * 3600e3));
  $("#add-rule").addEventListener("click", () => addRuleRow());
  f.addEventListener("submit", createExam);
  addRuleRow();
}

function addRuleRow() {
  const unit = el("select", {}, T.units.map(u => el("option", { value: u.id }, u.name)));
  const row = el("div", { class: "row rule", style: "margin-bottom:.4rem" },
    el("label", {}, "單元", unit),
    el("label", {}, "難度", el("select", { name: "difficulty" }, [1, 2, 3].map(d => el("option", { value: d }, DIFF_LABEL[d])))),
    el("label", {}, "題型", el("select", { name: "type" }, el("option", { value: "" }, "不限"),
      Object.entries(TYPE_LABEL).map(([v, l]) => el("option", { value: v }, l)))),
    el("label", {}, "題數", el("input", { name: "count", type: "number", min: 1, value: 5, style: "width:5rem" })),
    el("button", { type: "button", class: "small", onclick: () => row.remove() }, "移除"));
  row.unit = unit;
  $("#rules").append(row);
}

async function createExam(e) {
  e.preventDefault();
  const f = e.target;
  const rules = [...document.querySelectorAll("#rules .rule")].map(r => ({
    unit_id: +r.unit.value, difficulty: +r.querySelector("[name=difficulty]").value,
    type: r.querySelector("[name=type]").value || null, count: +r.querySelector("[name=count]").value,
  }));
  try {
    const exam = await api("/api/exams", { method: "POST", body: {
      title: f.title.value, class_id: +f.class_id.value, duration_minutes: +f.duration_minutes.value,
      opens_at: new Date(f.opens_at.value).toISOString(), closes_at: new Date(f.closes_at.value).toISOString(),
      shuffle_questions: f.shuffle_questions.checked, shuffle_options: f.shuffle_options.checked, rules,
    } });
    msg("#exam-msg", `已建立草稿「${exam.title}」，共 ${exam.question_count} 題、${exam.total_points} 分。確認後請按「發布」。`, "ok");
    await loadExams(); showExamDetail(exam.id);
  } catch (err) { msg("#exam-msg", err.message); }
}

async function loadExams() {
  T.exams = await api("/api/exams");
  const className = Object.fromEntries(T.classes.map(c => [c.id, c.name]));
  const label = x => `${x.title}（${className[x.class_id] || ""}，${EXAM_STATUS[x.status]}）`;
  fillSelect($("#grading-exam"), T.exams.filter(x => x.status !== "draft"), { label });
  fillSelect($("#stats-exam"), T.exams.filter(x => x.status !== "draft"), { label });
  // 重新整理抽題條件的單元選單
  document.querySelectorAll("#rules .rule").forEach(r => fillSelect(r.unit, T.units, { label: u => u.name }));
  $("#exam-list").replaceChildren(T.exams.length ? el("table", {},
    el("tr", {}, el("th", {}, "名稱"), el("th", {}, "班級"), el("th", {}, "開放"), el("th", {}, "結束"),
      el("th", { class: "num" }, "時限"), el("th", { class: "num" }, "題數／總分"), el("th", {}, "狀態"), el("th", {}, "")),
    T.exams.map(x => el("tr", {},
      el("td", {}, x.title), el("td", {}, className[x.class_id] || ""),
      el("td", {}, fmtTime(x.opens_at)), el("td", {}, fmtTime(x.closes_at)),
      el("td", { class: "num" }, `${x.duration_minutes} 分`), el("td", { class: "num" }, `${x.question_count}／${x.total_points}`),
      el("td", {}, el("span", { class: `badge ${x.status === "draft" ? "gray" : ""}` }, EXAM_STATUS[x.status])),
      el("td", {},
        el("button", { class: "small", onclick: () => showExamDetail(x.id) }, "檢視"), " ",
        x.status === "draft" ? el("button", { class: "small primary", onclick: () => examAction(x, "publish", "發布後學生即可在開放時間作答，且不能再改配分。確定發布？") }, "發布") : null,
        x.status === "published" ? el("button", { class: "small danger", onclick: () => examAction(x, "close", "提前結束後，作答中的學生會立即以已儲存的答案交卷。確定結束？") }, "結束") : null,
        x.status === "draft" ? el("button", { class: "small danger", onclick: async () => {
          if (!confirm("刪除此草稿？")) return; await api(`/api/exams/${x.id}`, { method: "DELETE" }); loadExams();
        } }, "刪除") : null),
    ))) : el("p", { class: "muted" }, "尚無考試。"));
}

async function examAction(exam, action, question) {
  if (!confirm(question)) return;
  try { await api(`/api/exams/${exam.id}/${action}`, { method: "POST" }); loadExams(); }
  catch (err) { alert(err.message); }
}

async function showExamDetail(id) {
  const x = await api(`/api/exams/${id}`);
  const box = $("#exam-detail");
  box.classList.remove("hidden");
  const total = el("span", {}, x.total_points);
  box.replaceChildren(
    el("h2", {}, `${x.title}（${EXAM_STATUS[x.status]}）`),
    el("p", { class: "muted" }, `共 ${x.question_count} 題，總分 `, total, " 分。"),
    ...x.questions.map(q => el("div", { class: "review-card" },
      el("div", {}, el("strong", {}, `${q.position}. `), el("span", { class: "badge" }, TYPE_LABEL[q.snapshot.type]), " ",
        el("span", { class: "badge gray" }, `${q.snapshot.unit_name}／${DIFF_LABEL[q.snapshot.difficulty]}`), " 配分 ",
        x.status === "draft"
          ? el("input", { type: "number", min: 0.5, step: 0.5, value: q.points, style: "width:5rem", onchange: async e => {
              try { const r = await api(`/api/exams/${x.id}/questions/${q.id}/points`, { method: "PUT", body: { points: +e.target.value } });
                total.textContent = r.total_points; } catch (err) { alert(err.message); }
            } })
          : q.points),
      el("div", { class: "answer" }, q.snapshot.stem),
      q.snapshot.options.length ? el("ul", {}, q.snapshot.options.map(o =>
        el("li", {}, o.content, o.is_correct ? el("span", { class: "badge" }, " 正解") : null))) : null,
      q.snapshot.rubric ? el("p", { class: "muted" }, `評分要點：${q.snapshot.rubric}`) : null,
    )));
  box.scrollIntoView({ behavior: "smooth" });
}

// ---------- 評分 ----------
function bindGrading() {
  $("#grading-exam").addEventListener("change", loadGrading);
  $("#grading-refresh").addEventListener("click", loadGrading);
  $("#run-ai").addEventListener("click", async () => {
    const id = $("#grading-exam").value; if (!id) return;
    try {
      const r = await api(`/api/grading/exams/${id}/run-ai`, { method: "POST" });
      msg("#grading-msg", `已送出 ${r.queued} 筆簡答給 AI 評分，完成後請按「重新整理」。`, "ok");
    } catch (err) { msg("#grading-msg", err.message); }
  });
}

async function loadGrading() {
  const id = $("#grading-exam").value;
  if (!id) { $("#attempt-list").replaceChildren(el("p", { class: "muted" }, "尚無已發布的考試。")); $("#review-queue").replaceChildren(); return; }
  const [att, queue] = await Promise.all([api(`/api/grading/exams/${id}/attempts`), api(`/api/grading/exams/${id}/review-queue`)]);
  $("#run-ai").disabled = !queue.ai_available;
  $("#run-ai").title = queue.ai_available ? "" : "AI 評分未啟用（請設定 .env）";
  $("#attempt-list").replaceChildren(att.attempts.length ? el("table", {},
    el("tr", {}, el("th", {}, "學號"), el("th", {}, "姓名"), el("th", {}, "狀態"), el("th", {}, "交卷時間"),
      el("th", { class: "num" }, "待覆核"), el("th", { class: "num" }, "總分"), el("th", {}, "")),
    att.attempts.map(a => el("tr", {},
      el("td", {}, a.student_no), el("td", {}, a.name),
      el("td", {}, el("span", { class: `badge ${a.status === "graded" ? "" : "warn"}` }, STATUS_LABEL[a.status]),
        a.auto_submitted ? el("span", { class: "badge gray" }, " 逾時自動交卷") : null),
      el("td", {}, fmtTime(a.submitted_at)), el("td", { class: "num" }, a.pending_review ?? "—"),
      el("td", { class: "num" }, num(a.total_score)),
      el("td", {}, a.status === "in_progress" ? null : el("button", { class: "small", onclick: () => showAttempt(a.attempt_id) }, "明細")),
    ))) : el("p", { class: "muted" }, "尚無學生作答。"));

  const pendingTotal = queue.questions.reduce((n, q) => n + q.answers.filter(a => !a.reviewed).length, 0);
  $("#review-queue").replaceChildren(
    el("p", {}, pendingTotal ? `尚有 ${pendingTotal} 筆待覆核。` : "簡答題已全部覆核完成。"),
    ...queue.questions.map(q => el("div", { class: "panel" },
      el("h3", {}, `第 ${q.position} 題（${q.points} 分）`),
      el("div", { class: "answer" }, q.stem),
      q.rubric ? el("p", { class: "muted" }, `評分要點：${q.rubric}`) : null,
      q.reference_answer ? el("p", { class: "muted" }, `參考答案：${q.reference_answer}`) : null,
      ...q.answers.map(a => reviewCard(a, q.points)))));
}

function reviewCard(a, points) {
  const score = el("input", { type: "number", min: 0, max: points, step: 0.5, style: "width:5rem",
    value: a.final_score ?? a.ai_suggested_score ?? "" });
  const comment = el("input", { placeholder: "評語（選填）", value: a.teacher_comment || "", class: "grow" });
  const state = el("span", { class: "muted" });
  const save = async (url, body) => {
    try {
      const r = await api(url, { method: url.endsWith("accept-ai") ? "POST" : "PUT", body });
      state.textContent = `已定分 ${r.final_score}${r.attempt_status === "graded" ? `，全卷完成：${r.attempt_total} 分` : ""}`;
      card.classList.add("done"); score.value = r.final_score;
    } catch (err) { state.textContent = err.message; }
  };
  let ai = null;
  if (a.ai_status === "pending") ai = el("div", { class: "ai-box" }, "AI 評分中…");
  else if (a.ai_status === "failed") ai = el("div", { class: "ai-box failed" }, `AI 評分失敗：${a.ai_rationale || ""}`);
  else if (a.ai_status === "done") ai = el("div", { class: "ai-box" }, el("strong", {}, `AI 建議：${a.ai_suggested_score} / ${points}`), "\n", a.ai_rationale || "");
  const card = el("div", { class: `review-card ${a.reviewed ? "done" : ""}` },
    el("div", {}, el("strong", {}, `${a.student_no} ${a.name}`), " ",
      a.reviewed ? el("span", { class: "badge" }, `已定分 ${a.final_score}`) : el("span", { class: "badge warn" }, "待覆核")),
    el("div", { class: "answer" }, a.text || "（未作答）"),
    ai,
    el("div", { class: "row" },
      el("label", {}, "老師給分", score), comment,
      el("button", { class: "primary small", onclick: () => {
        const v = parseFloat(score.value);
        if (Number.isNaN(v) || v < 0 || v > points) { state.textContent = `請輸入 0 到 ${points} 之間的分數`; return; }
        save(`/api/grading/answers/${a.answer_id}`, { final_score: v, teacher_comment: comment.value || null });
      } }, "確定給分"),
      a.ai_status === "done" && !a.reviewed ? el("button", { class: "small", onclick: () => save(`/api/grading/answers/${a.answer_id}/accept-ai`) }, "採用 AI 建議") : null,
      state));
  return card;
}

async function showAttempt(id) {
  const d = await api(`/api/grading/attempts/${id}`);
  const box = $("#attempt-detail");
  box.classList.remove("hidden");
  box.replaceChildren(
    el("h2", {}, `${d.student_no} ${d.name}｜${STATUS_LABEL[d.status]}｜總分 ${num(d.total_score)}`),
    el("table", {}, el("tr", {}, el("th", {}, "題"), el("th", {}, "題型"), el("th", {}, "作答"), el("th", { class: "num" }, "得分"), el("th", {}, "人工調整")),
      d.items.map(it => {
        const opts = Object.fromEntries((it.snapshot.options || []).map(o => [o.id, o]));
        const resp = it.response || {};
        const answerText = it.snapshot.type === "short_answer" ? (resp.text || "（未作答）")
          : ((resp.selected || []).map(i => opts[i]?.content).join("、") || "（未作答）");
        const correct = (it.snapshot.options || []).filter(o => o.is_correct).map(o => o.content).join("、");
        const input = el("input", { type: "number", min: 0, max: it.points, step: 0.5, value: it.final_score ?? "", style: "width:5rem" });
        return el("tr", {},
          el("td", {}, it.position), el("td", {}, TYPE_LABEL[it.snapshot.type]),
          el("td", {}, answerText, correct ? el("div", { class: "muted" }, `正解：${correct}`) : null),
          el("td", { class: "num" }, `${num(it.final_score)} / ${it.points}`),
          el("td", {}, input, " ", el("button", { class: "small", onclick: async () => {
            try { await api(`/api/grading/answers/${it.answer_id}`, { method: "PUT", body: { final_score: +input.value, teacher_comment: "人工調整" } });
              showAttempt(id); loadGrading(); } catch (err) { alert(err.message); }
          } }, "更新")));
      })));
  box.scrollIntoView({ behavior: "smooth" });
}

// ---------- 統計 ----------
function bindStats() {
  $("#stats-exam").addEventListener("change", loadStats);
  $("#stats-refresh").addEventListener("click", loadStats);
  $("#stats-export").addEventListener("click", async e => {
    e.preventDefault();
    const res = await api(`/api/stats/exams/${$("#stats-exam").value}/export.csv`, { raw: true });
    download(res, "scores.csv");
  });
}

async function loadStats() {
  const id = $("#stats-exam").value;
  $("#stats-export").classList.toggle("hidden", !id);
  if (!id) { $("#stats-body").replaceChildren(el("p", { class: "muted" }, "尚無已發布的考試。")); return; }
  const s = await api(`/api/stats/exams/${id}`);
  const m = s.summary;
  const maxCount = Math.max(1, ...s.distribution.map(b => b.count));
  const kpi = (k, v) => el("div", { class: "kpi" }, el("div", { class: "v" }, v), el("div", { class: "k" }, k));
  $("#stats-body").replaceChildren(
    el("div", { class: "panel" },
      el("h2", {}, `${s.title}（滿分 ${s.total_points}）`),
      s.pending_review_count ? el("div", { class: "msg error" }, `尚有 ${s.pending_review_count} 份未完成覆核，未列入統計。`) : null,
      el("div", { class: "kpis" },
        kpi("已評分人數", `${s.graded_count} / ${s.attempt_count}`), kpi("平均", num(m.mean)), kpi("中位數", num(m.median)),
        kpi("標準差", num(m.stdev)), kpi("最高", num(m.max)), kpi("最低", num(m.min)), kpi("缺考", s.absent.length))),
    el("div", { class: "panel" },
      el("h2", {}, "分數分布（得分率 %）"),
      el("div", { class: "bars", role: "img", "aria-label": "分數分布長條圖" },
        s.distribution.map(b => el("div", { class: "bar", title: `${b.range}%：${b.count} 人` },
          el("span", { class: "cnt" }, b.count || ""),
          el("div", { class: "fill", style: `height:${(b.count / maxCount) * 100}%` }),
          el("span", { class: "lbl" }, b.range))))),
    el("div", { class: "panel row", style: "align-items:flex-start" },
      el("div", { class: "grow" }, el("h2", {}, "單元掌握度"),
        el("table", {}, s.by_unit.map(u => el("tr", {}, el("td", {}, u.unit_name), el("td", {}, meter(u.rate)))))),
      el("div", { class: "grow" }, el("h2", {}, "難度別得分率"),
        el("table", {}, s.by_difficulty.map(d => el("tr", {}, el("td", {}, DIFF_LABEL[d.difficulty]), el("td", {}, meter(d.rate))))))),
    el("div", { class: "panel" },
      el("h2", {}, "各題分析"),
      el("p", { class: "muted" }, "答對率：簡答題為平均得分率。鑑別度＝高分組（前 27%）答對率 − 低分組（後 27%）答對率，低於 0.2 建議檢視題目。"),
      el("table", {}, el("tr", {}, el("th", {}, "題"), el("th", {}, "題型"), el("th", {}, "單元／難度"), el("th", {}, "題幹"),
        el("th", {}, "答對率"), el("th", { class: "num" }, "鑑別度")),
        s.questions.map(q => el("tr", {},
          el("td", {}, q.position), el("td", {}, TYPE_LABEL[q.type]), el("td", {}, `${q.unit_name}／${DIFF_LABEL[q.difficulty]}`),
          el("td", {}, q.stem), el("td", {}, meter(q.correct_rate)),
          el("td", { class: "num" }, q.discrimination === null ? "—" : q.discrimination,
            q.discrimination !== null && q.discrimination < 0.2 ? el("span", { class: "badge warn" }, " 待檢視") : null))))),
    s.absent.length ? el("div", { class: "panel" }, el("h2", {}, "缺考名單"),
      el("p", {}, s.absent.map(a => `${a.student_no} ${a.name}`).join("、"))) : null);
}

// =====================================================================
//                               學生頁
// =====================================================================
const S = { attempt: null, timerId: null, deadline: null, saveTimers: {}, submitting: false };

function initStudent() {
  initAuth("/api/auth/student", () => loadMyExams());
  $("#submit").addEventListener("click", () => submitPaper(false));
}

function showOnly(id) {
  for (const s of ["exam-list", "paper", "done"]) $(`#${s}`).classList.toggle("hidden", s !== id);
}

async function loadMyExams() {
  stopTimer();
  showOnly("exam-list");
  $("#title").textContent = "學生作答";
  const list = await api("/api/student/exams");
  const box = $("#exam-list");
  if (!list.length) { box.replaceChildren(el("div", { class: "panel" }, "目前沒有考試。")); return; }
  box.replaceChildren(...list.map(x => {
    let action;
    if (x.attempt_status === "in_progress") action = el("button", { class: "primary", onclick: () => openExam(x.exam_id) }, "繼續作答");
    else if (x.attempt_status) action = el("span", { class: "badge" }, x.total_score !== null ? `得分 ${x.total_score} / ${x.total_points}` : "已交卷，等待評分");
    else if (x.can_start) action = el("button", { class: "primary", onclick: () => {
      if (confirm(`開始後計時 ${x.duration_minutes} 分鐘，中途離開也會繼續計時。確定開始？`)) openExam(x.exam_id);
    } }, "開始作答");
    else action = el("span", { class: "badge gray" }, "未開放");
    return el("div", { class: "panel row" },
      el("div", { class: "grow" }, el("h2", {}, x.title),
        el("div", { class: "muted" }, `${x.question_count} 題，${x.total_points} 分，時限 ${x.duration_minutes} 分鐘`),
        el("div", { class: "muted" }, `開放時間：${fmtTime(x.opens_at)} – ${fmtTime(x.closes_at)}`)),
      action);
  }));
}

async function openExam(examId) {
  try { renderPaper(await api(`/api/student/exams/${examId}/start`, { method: "POST" })); }
  catch (err) { alert(err.message); loadMyExams(); }
}

function renderPaper(view) {
  if (view.status !== "in_progress") { showDone(view.status, view.total_score); return; }
  S.attempt = view;
  showOnly("paper");
  $("#title").textContent = view.exam_title;
  msg("#paper-msg", "");
  $("#questions").replaceChildren(...view.items.map(item => {
    const status = el("span", { class: "save-state" });
    const header = el("div", { class: "row" }, el("strong", { class: "grow" }, `第 ${item.number} 題（${TYPE_LABEL[item.type]}，${item.points} 分）`), status);
    let body;
    if (item.type === "short_answer") {
      const ta = el("textarea", { maxlength: 5000, rows: 5 });
      ta.value = item.response.text || "";
      ta.addEventListener("input", () => { item.response = { text: ta.value }; queueSave(item, status, 800); });
      ta.addEventListener("blur", () => queueSave(item, status, 0));
      body = ta;
    } else {
      const multi = item.type === "multiple";
      const selected = new Set(item.response.selected || []);
      body = el("div", {}, item.options.map((o, i) => {
        const input = el("input", { type: multi ? "checkbox" : "radio", name: `q${item.exam_question_id}`, checked: selected.has(o.id) });
        input.addEventListener("change", () => {
          const boxes = [...body.querySelectorAll("input")];
          item.response = { selected: item.options.filter((_, j) => boxes[j].checked).map(x => x.id) };
          queueSave(item, status, 0);
        });
        return el("label", { class: "choice" }, input, `${String.fromCharCode(65 + i)}. `, o.content);
      }));
      if (multi) body.prepend(el("div", { class: "muted" }, "（複選：須全部選對才給分）"));
    }
    return el("div", { class: "question" }, header, el("div", { class: "stem" }, item.stem), body);
  }));
  updateAnsweredCount();
  startTimer(view.remaining_seconds);
}

function isAnswered(item) {
  return item.type === "short_answer" ? !!(item.response.text || "").trim() : (item.response.selected || []).length > 0;
}

function updateAnsweredCount() {
  const items = S.attempt?.items || [];
  $("#answered-count").textContent = `已作答 ${items.filter(isAnswered).length} / ${items.length} 題`;
}

function queueSave(item, status, delay) {
  updateAnsweredCount();
  clearTimeout(S.saveTimers[item.exam_question_id]);
  status.textContent = "尚未儲存…";
  S.saveTimers[item.exam_question_id] = setTimeout(() => saveItem(item, status), delay);
}

async function saveItem(item, status) {
  delete S.saveTimers[item.exam_question_id];
  const body = { exam_question_id: item.exam_question_id, ...item.response };
  try {
    const r = await api(`/api/student/attempts/${S.attempt.attempt_id}/answers`, { method: "PUT", body });
    status.textContent = `已儲存 ${fmtTime(r.saved_at).slice(-5)}`;
    syncDeadline(r.remaining_seconds);
  } catch (err) {
    status.textContent = "儲存失敗";
    if (err.status === 409) { msg("#paper-msg", err.message); finishFromServer(); }
    else msg("#paper-msg", `${err.message}（請檢查網路，答案會在下次修改時重新儲存）`);
  }
}

async function flushSaves() {
  const pending = Object.keys(S.saveTimers);
  for (const id of pending) clearTimeout(S.saveTimers[id]);
  await Promise.all(pending.map(id => {
    const item = S.attempt.items.find(i => String(i.exam_question_id) === id);
    const status = el("span");
    return saveItem(item, status);
  }));
}

async function submitPaper(auto) {
  if (S.submitting || !S.attempt) return;
  if (!auto) {
    const left = S.attempt.items.filter(i => !isAnswered(i)).length;
    if (!confirm(left ? `還有 ${left} 題未作答，確定交卷？` : "確定交卷？交卷後不能再修改。")) return;
  }
  S.submitting = true;
  $("#submit").disabled = true;
  try {
    await flushSaves();
    const r = await api(`/api/student/attempts/${S.attempt.attempt_id}/submit`, { method: "POST" });
    showDone(r.status, r.total_score, auto);
  } catch (err) {
    msg("#paper-msg", `交卷失敗：${err.message}。請再按一次交卷。`);
    $("#submit").disabled = false;
  } finally { S.submitting = false; }
}

async function finishFromServer() {
  stopTimer();
  try { const v = await api(`/api/student/attempts/${S.attempt.attempt_id}`); showDone(v.status, v.total_score, true); }
  catch { /* 保留目前畫面與訊息 */ }
}

function showDone(status, total, auto = false) {
  stopTimer();
  S.attempt = null;
  showOnly("done");
  $("#done").replaceChildren(
    el("h2", {}, auto ? "作答時間到，已自動交卷" : "已交卷"),
    el("p", {}, status === "graded" && total !== null ? `得分：${total}` : "簡答題由老師評分後即可查看成績。"),
    el("button", { onclick: loadMyExams }, "回到考試列表"));
}

// 倒數計時：以伺服器回傳的剩餘秒數為準，只負責顯示
function startTimer(seconds) {
  stopTimer();
  syncDeadline(seconds);
  const t = $("#timer");
  t.classList.remove("hidden");
  const tick = () => {
    const left = Math.max(0, Math.round((S.deadline - Date.now()) / 1000));
    const mm = String(Math.floor(left / 60)).padStart(2, "0"), ss = String(left % 60).padStart(2, "0");
    t.textContent = `剩餘 ${mm}:${ss}`;
    t.classList.toggle("low", left <= 300);
    if (left <= 0) { stopTimer(); submitPaper(true); }
  };
  tick();
  S.timerId = setInterval(tick, 1000);
}
function syncDeadline(seconds) { S.deadline = Date.now() + seconds * 1000; }
function stopTimer() { clearInterval(S.timerId); S.timerId = null; $("#timer").classList.add("hidden"); }

window.addEventListener("beforeunload", e => {
  if (PAGE === "student" && S.attempt && Object.keys(S.saveTimers).length) { e.preventDefault(); e.returnValue = ""; }
});

if (PAGE === "teacher") initTeacher(); else initStudent();
