"use strict";
// Plain JS, no build step. All user/PDF text is inserted with textContent.

const $ = (s) => document.querySelector(s);
const el = (tag, props = {}, ...kids) => {
  const e = Object.assign(document.createElement(tag), props);
  for (const k of kids) e.append(k);
  return e;
};

const TYPES = [["text", "Text"], ["number", "Number"], ["number:eu", "Number (1.234,56)"],
  ["date:dmy", "Date d/m/y"], ["date:mdy", "Date m/d/y"], ["date:ymd", "Date y/m/d"]];

const state = {
  user: null, signup: false, features: {},
  table: null, filename: "",
  fields: [],          // [{id, name, required, type}]
  assign: [],          // per detected column: field id or null
  template: null,      // matched / loaded template {id, name}
  output: null,        // {fields, rows}
};
let nextId = 1;

async function api(path, opts = {}) {
  const headers = { "X-Requested-With": "pdfrows", ...(opts.headers || {}) };
  if (opts.json !== undefined) { headers["Content-Type"] = "application/json"; opts.body = JSON.stringify(opts.json); }
  const res = await fetch(path, { method: opts.method || (opts.body ? "POST" : "GET"), headers, body: opts.body, credentials: "same-origin" });
  if (opts.raw) { if (!res.ok) throw new Error((await res.json()).error || res.statusText); return res; }
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw Object.assign(new Error(data.error || res.statusText), { status: res.status, data });
  return data;
}

function flash(msg, ok = false) {
  const f = $("#flash");
  if (!msg) { f.hidden = true; return; }
  f.textContent = msg; f.className = "flash" + (ok ? " ok" : ""); f.hidden = false;
  if (ok) setTimeout(() => { if (f.textContent === msg) f.hidden = true; }, 4000);
}

// ------------------------------------------------------------------ views

function show(view) {
  document.querySelectorAll(".view").forEach((v) => (v.hidden = v.id !== "view-" + view));
  document.querySelectorAll(".navbtn").forEach((b) => b.classList.toggle("active", b.dataset.view === view));
  if (view === "templates") loadTemplates();
  if (view === "admin") loadUsers();
}

async function boot() {
  const me = await api("/api/me");
  state.user = me.user;
  state.features = me.features || {};
  $("#opt-ocr-wrap").hidden = !state.features.ocr;
  $("#ocr-summary").hidden = !state.features.ocr;
  $("#drop-note").textContent = (state.features.ocr ? "Text PDFs, or scanned ones with OCR. " : "Text-based PDFs only. ") +
    `Up to ${state.features.max_mb} MB. The file is processed in memory and never stored.`;
  $("#nav").hidden = !me.user;
  if (!me.user) {
    state.signup = !!me.first_user;
    $("#first-user-note").hidden = !me.first_user;
    $("#auth-toggle-wrap").hidden = me.registration === "closed";
    $("#signup-closed").hidden = me.registration !== "closed";
    renderAuth(); show("auth"); return;
  }
  $("#whoami").textContent = me.user.username + (me.user.is_admin ? " (admin)" : "");
  $("#nav-admin").hidden = !me.user.is_admin;
  if (me.user.status !== "approved") {
    $("#nav").querySelectorAll(".navbtn").forEach((b) => (b.hidden = true));
    $("#pending-name").textContent = me.user.username;
    show("pending"); return;
  }
  $("#nav").querySelectorAll(".navbtn").forEach((b) => (b.hidden = b.id === "nav-admin" && !me.user.is_admin));
  show("extract");
}

function renderAuth() {
  $("#auth-title").textContent = state.signup ? "Create an account" : "Sign in";
  $("#auth-submit").textContent = state.signup ? "Create account" : "Sign in";
  $("#auth-toggle").textContent = state.signup ? "I already have an account" : "Create an account";
  $("#auth-form").password.autocomplete = state.signup ? "new-password" : "current-password";
}

$("#auth-toggle").onclick = () => { state.signup = !state.signup; renderAuth(); };
$("#auth-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api(state.signup ? "/api/register" : "/api/login", { json: { username: f.username.value, password: f.password.value } });
    f.reset(); flash(""); boot();
  } catch (err) { flash(err.message); }
};
$("#logout").onclick = async () => { await api("/api/logout", { method: "POST" }); resetExtract(); boot(); };
$("#pending-refresh").onclick = boot;
document.querySelectorAll(".navbtn").forEach((b) => (b.onclick = () => { flash(""); show(b.dataset.view); }));

// ------------------------------------------------------------------ upload

const drop = $("#drop");
$("#file").onchange = (e) => e.target.files[0] && upload(e.target.files[0]);
drop.ondragover = (e) => { e.preventDefault(); drop.classList.add("over"); };
drop.ondragleave = () => drop.classList.remove("over");
drop.ondrop = (e) => { e.preventDefault(); drop.classList.remove("over"); e.dataTransfer.files[0] && upload(e.dataTransfer.files[0]); };

function resetExtract() {
  Object.assign(state, { table: null, template: null, output: null, fields: [], assign: [] });
  ["#matched", "#mapping", "#results"].forEach((s) => ($(s).hidden = true));
}

async function upload(file) {
  resetExtract(); flash("");
  state.filename = file.name;
  const fd = new FormData(); fd.append("file", file);
  if ($("#opt-pages").value.trim()) fd.append("pages", $("#opt-pages").value.trim());
  if ($("#opt-password").value) fd.append("password", $("#opt-password").value);
  if ($("#opt-ocr").checked && state.features.ocr) fd.append("ocr", "1");
  $("#busy").hidden = false;
  try {
    const r = await api("/api/extract", { method: "POST", body: fd });
    state.table = r.table;
    if (r.template) {
      loadMapping(r.template.fields, r.template.required, r.template.assign, r.template.types);
      state.template = { id: r.template.id, name: r.template.name };
      state.output = r.output;
      $("#matched-name").textContent = r.template.name;
      $("#matched-meta").textContent = `(${Math.round(r.template.score * 100)}% layout match, used ${r.template.times_used}×)`;
      $("#matched").hidden = false;
      renderResults();
    } else {
      // New layout: start with one field per detected column, mapped 1:1.
      const names = r.table.columns.map((c) => c.label);
      loadMapping(names, [], names);
      $("#mapping").hidden = false;
      renderMapping(); refresh();
    }
  } catch (err) {
    const code = err.data && err.data.code;
    if (code === "password") { $("#upload-options").open = true; $("#opt-password").focus(); }
    if (code === "no_text" && err.data.ocr_available) {
      $("#upload-options").open = true; $("#opt-ocr").checked = true;
      flash(err.message + " OCR is now ticked under Options: pick the file again.");
    } else {
      flash(err.message);
    }
  } finally {
    $("#busy").hidden = true; $("#file").value = "";
  }
}

function loadMapping(fieldNames, required, assignNames, types = {}) {
  state.fields = fieldNames.map((n) => ({ id: nextId++, name: n, required: required.includes(n), type: types[n] || "text" }));
  const byName = Object.fromEntries(state.fields.map((f) => [f.name, f.id]));
  state.assign = assignNames.map((n) => (n && byName[n]) || null);
}

$("#matched-edit").onclick = () => { $("#matched").hidden = true; $("#mapping").hidden = false; renderMapping(); };

// ------------------------------------------------------------------ mapping

function renderMapping() {
  const ol = $("#fields"); ol.replaceChildren();
  state.fields.forEach((f, i) => {
    const name = el("input", { className: "fname", value: f.name, maxLength: 60, ariaLabel: "Field name" });
    name.oninput = () => { f.name = name.value; renderDetected(); refreshSoon(); };
    const req = el("input", { type: "checkbox", checked: f.required });
    req.onchange = () => { f.required = req.checked; refresh(); };
    const type = el("select", { ariaLabel: "Value type", title: "Clean up values" });
    TYPES.forEach(([v, label]) => type.append(el("option", { value: v, textContent: label, selected: f.type === v })));
    type.onchange = () => { f.type = type.value; refresh(); };
    const btn = (label, title, fn, disabled = false) => { const b = el("button", { type: "button", className: "small", textContent: label, title, disabled }); b.onclick = fn; return b; };
    ol.append(el("li", {}, el("div", { className: "row" },
      name,
      type,
      el("label", { className: "row inline" }, req, " required"),
      btn("↑", "Move up", () => move(i, -1), i === 0),
      btn("↓", "Move down", () => move(i, 1), i === state.fields.length - 1),
      btn("✕", "Remove field", () => removeField(f.id)),
    )));
  });
  const t = state.table;
  $("#detect-meta").textContent = `${t.pages} page(s), ${t.columns.length} columns, ${t.rows.length} data rows detected` +
    (t.has_header ? "" : " (no header row found, columns are numbered)") + ` in ${state.filename}.`;
  $("#warnings").replaceChildren(...t.warnings.map((w) => el("li", { textContent: w })));
  renderDetected();
}

function move(i, d) { const f = state.fields; [f[i], f[i + d]] = [f[i + d], f[i]]; renderMapping(); refresh(); }
function removeField(id) {
  state.fields = state.fields.filter((f) => f.id !== id);
  state.assign = state.assign.map((a) => (a === id ? null : a));
  renderMapping(); refresh();
}
$("#add-field").onsubmit = (e) => {
  e.preventDefault();
  const n = $("#new-field").value.trim(); if (!n) return;
  state.fields.push({ id: nextId++, name: n, required: false, type: "text" });
  $("#new-field").value = ""; renderMapping(); refresh();
};
document.querySelectorAll(".preset").forEach((b) => (b.onclick = () => {
  const names = b.dataset.preset.split(",");
  const norm = (s) => s.toLowerCase().replace(/[^a-z0-9]/g, "");
  state.fields = names.map((n) => ({ id: nextId++, name: n, required: false, type: "text" }));
  // Re-map columns whose header matches a preset field name.
  state.assign = state.table.columns.map((c) => (state.fields.find((f) => norm(f.name) === norm(c.label)) || {}).id || null);
  renderMapping(); refresh();
}));

function renderDetected() {
  const t = state.table, tbl = $("#detected");
  const head = el("tr");
  t.columns.forEach((c, i) => {
    const sel = el("select", { ariaLabel: `Field for column ${c.label}` });
    sel.append(el("option", { value: "", textContent: "Skip" }));
    state.fields.forEach((f) => sel.append(el("option", { value: f.id, textContent: f.name || "(unnamed)", selected: state.assign[i] === f.id })));
    sel.onchange = () => { state.assign[i] = sel.value ? Number(sel.value) : null; renderDetected(); refresh(); };
    head.append(el("th", {}, el("div", { className: "detlabel", textContent: c.label }), sel));
  });
  const body = el("tbody");
  t.rows.slice(0, 12).forEach((r) => body.append(el("tr", {}, ...r.map((v, i) => el("td", { textContent: v, className: state.assign[i] ? "" : "skip" })))));
  tbl.replaceChildren(el("thead", {}, head), body);
}

function typesPayload() {
  const out = {};
  state.fields.forEach((f) => { if (f.type && f.type !== "text") out[f.name.trim()] = f.type; });
  return out;
}

let timer;
function refreshSoon() { clearTimeout(timer); timer = setTimeout(refresh, 300); }
async function refresh() {
  const byId = Object.fromEntries(state.fields.map((f) => [f.id, f.name.trim()]));
  try {
    state.output = await api("/api/apply", { json: {
      fields: state.fields.map((f) => f.name.trim()),
      required: state.fields.filter((f) => f.required).map((f) => f.name.trim()),
      assign: state.assign.map((a) => (a ? byId[a] : null)),
      types: typesPayload(),
      rows: state.table.rows,
    } });
    flash(""); renderResults();
  } catch (err) { $("#results").hidden = true; flash(err.message); }
}

// ------------------------------------------------------------------ results

function renderResults() {
  const o = state.output;
  $("#results").hidden = false;
  $("#results-title").textContent = state.template && !$("#matched").hidden ? "Results" : "4. Results";
  $("#results-meta").textContent = `${o.rows.length} row(s) × ${o.fields.length} field(s)`;
  $("#output").replaceChildren(
    el("thead", {}, el("tr", {}, ...o.fields.map((f) => el("th", { textContent: f })))),
    el("tbody", {}, ...o.rows.slice(0, 500).map((r) => el("tr", {}, ...r.map((v) => el("td", { textContent: v }))))),
  );
  $("#template-name").value = state.template ? state.template.name : "";
  $("#save-btn").textContent = state.template ? "Update template" : "Save template";
}

$("#download").onclick = async () => {
  try {
    const res = await api("/api/csv", { raw: true, json: { ...state.output, filename: state.filename } });
    const url = URL.createObjectURL(await res.blob());
    const a = el("a", { href: url, download: state.filename.replace(/\.pdf$/i, "") + ".csv" });
    document.body.append(a); a.click(); a.remove(); URL.revokeObjectURL(url);
  } catch (err) { flash(err.message); }
};

$("#save-template").onsubmit = async (e) => {
  e.preventDefault();
  const byId = Object.fromEntries(state.fields.map((f) => [f.id, f.name.trim()]));
  const body = {
    name: $("#template-name").value.trim(),
    fields: state.fields.map((f) => f.name.trim()),
    required: state.fields.filter((f) => f.required).map((f) => f.name.trim()),
    assign: state.assign.map((a) => (a ? byId[a] : null)),
    types: typesPayload(),
    signature: state.table.signature,
  };
  try {
    const sameName = state.template && state.template.name === body.name;
    const r = sameName
      ? await api(`/api/templates/${state.template.id}`, { method: "PUT", json: body })
      : await api("/api/templates", { json: body });
    state.template = { id: r.template.id, name: r.template.name };
    $("#save-btn").textContent = "Update template";
    flash(`Template “${r.template.name}” saved. PDFs with this layout will now be extracted automatically.`, true);
  } catch (err) { flash(err.message); }
};

// ------------------------------------------------------------------ templates tab

async function loadTemplates() {
  try {
    const { templates } = await api("/api/templates");
    $("#tpl-empty").hidden = templates.length > 0;
    $("#tpl-table").replaceChildren(
      el("thead", {}, el("tr", {}, ...["Name", "Output fields", "Used", "Updated", ""].map((h) => el("th", { textContent: h })))),
      el("tbody", {}, ...templates.map((t) => {
        const del = el("button", { className: "small", textContent: "Delete" });
        del.onclick = async () => {
          if (!confirm(`Delete template “${t.name}”?`)) return;
          try { await api(`/api/templates/${t.id}`, { method: "DELETE" }); loadTemplates(); } catch (err) { flash(err.message); }
        };
        return el("tr", {},
          el("td", { textContent: t.name }), el("td", { textContent: t.fields.join(", ") }),
          el("td", { textContent: `${t.times_used}×` }), el("td", { textContent: t.updated_at }), el("td", {}, del));
      })),
    );
  } catch (err) { flash(err.message); }
}

// ------------------------------------------------------------------ account tab

$("#password-form").onsubmit = async (e) => {
  e.preventDefault();
  const f = e.target;
  try {
    await api("/api/password", { json: { current_password: f.current.value, new_password: f.next.value } });
    f.reset(); flash("Password changed. Other devices are signed out.", true);
  } catch (err) { flash(err.message); }
};

// ------------------------------------------------------------------ admin tab

async function loadUsers() {
  try {
    const { users } = await api("/api/admin/users");
    const act = (u, action, label) => {
      const b = el("button", { className: "small", textContent: label });
      b.onclick = async () => {
        if (action === "delete" && !confirm(`Delete ${u.username} and their templates?`)) return;
        try { await api(`/api/admin/users/${u.id}`, { json: { action } }); loadUsers(); } catch (err) { flash(err.message); }
      };
      return b;
    };
    $("#users-table").replaceChildren(
      el("thead", {}, el("tr", {}, ...["User", "Status", "Role", "Joined", ""].map((h) => el("th", { textContent: h })))),
      el("tbody", {}, ...users.map((u) => {
        const me = u.id === state.user.id;
        const actions = el("td", { className: "row" });
        if (!me) {
          if (u.status !== "approved") actions.append(act(u, "approve", "Approve"));
          if (u.status === "pending") actions.append(act(u, "reject", "Reject"));
          actions.append(u.is_admin ? act(u, "revoke_admin", "Remove admin") : act(u, "make_admin", "Make admin"));
          actions.append(act(u, "sign_out", "Sign out everywhere"));
          actions.append(act(u, "delete", "Delete"));
        }
        return el("tr", {},
          el("td", { textContent: u.username + (me ? " (you)" : "") }),
          el("td", {}, el("span", { className: "pill " + u.status, textContent: u.status })),
          el("td", { textContent: u.is_admin ? "admin" : "user" }),
          el("td", { textContent: u.created_at }), actions);
      })),
    );
  } catch (err) { flash(err.message); }
}

boot().catch((err) => flash(err.message));
