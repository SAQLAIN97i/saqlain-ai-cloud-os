const STORAGE_KEY = "saqlain-ai-cloud-os.tasks.v1";
const ACTIVITY_KEY = "saqlain-ai-cloud-os.activity.v1";
const statuses = ["queued", "running", "waiting_approval", "completed", "failed", "cancelled"];
let activeFilter = "all";

function read(key, fallback) {
  try { const value = JSON.parse(localStorage.getItem(key)); return Array.isArray(value) ? value : fallback; }
  catch { return fallback; }
}
function write(key, value) { localStorage.setItem(key, JSON.stringify(value)); }
function tasks() { return read(STORAGE_KEY, []); }
function activity() { return read(ACTIVITY_KEY, []); }
function record(message) {
  const entries = activity();
  entries.unshift({message, at: new Date().toISOString()});
  write(ACTIVITY_KEY, entries.slice(0, 15));
}
function escapeHTML(value) {
  return String(value).replace(/[&<>"']/g, c => ({"&":"&amp;","<":"&lt;",">":"&gt;",'"':"&quot;","'":"&#39;"}[c]));
}
function prettyStatus(status) { return status.replaceAll("_", " ").replace(/^./, c => c.toUpperCase()); }
function formatDate(value) {
  const date = new Date(value);
  return Number.isNaN(date.getTime()) ? "" : date.toLocaleString([], {month:"short",day:"numeric",hour:"numeric",minute:"2-digit"});
}
function render() {
  const all = tasks();
  document.querySelector("#total-count").textContent = all.length;
  document.querySelector("#running-count").textContent = all.filter(t => t.status === "running").length;
  document.querySelector("#completed-count").textContent = all.filter(t => t.status === "completed").length;
  document.querySelector("#nav-task-count").textContent = all.length;
  const filtered = all.filter(t => activeFilter === "all" || t.status === activeFilter);
  document.querySelector("#task-summary").textContent = filtered.length + (filtered.length === 1 ? " task" : " tasks");
  const list = document.querySelector("#task-list");
  if (!filtered.length) {
    list.innerHTML = '<div class="empty-state"><span>☷</span><b>' + (all.length ? "No matching tasks" : "No tasks yet") + '</b><p>' + (all.length ? "Choose another filter to see your tasks." : "Create your first task to start organizing your workspace.") + '</p>' + (all.length ? "" : '<button class="primary-btn" id="empty-create">Create your first task</button>') + '</div>';
    document.querySelector("#empty-create")?.addEventListener("click", openDialog);
  } else {
    list.innerHTML = filtered.slice().reverse().map(t => '<article class="task-card"><div class="task-symbol">☷</div><div class="task-info"><b>' + escapeHTML(t.title) + '</b><p>' + escapeHTML(t.description || "No description") + '</p></div><time class="task-date">' + formatDate(t.created_at) + '</time><span class="task-status ' + escapeHTML(t.status) + '">' + prettyStatus(t.status) + '</span><select aria-label="Change status for ' + escapeHTML(t.title) + '" data-task-id="' + escapeHTML(t.id) + '">' + statuses.map(s => '<option value="' + s + '"' + (s === t.status ? " selected" : "") + '>' + prettyStatus(s) + '</option>').join("") + '</select></article>').join("");
    list.querySelectorAll("select[data-task-id]").forEach(select => select.addEventListener("change", () => updateStatus(select.dataset.taskId, select.value)));
  }
  const feed = activity();
  document.querySelector("#activity-list").innerHTML = feed.length ? feed.map(a => '<div class="activity-item"><span>•</span><span>' + escapeHTML(a.message) + '</span><time>' + formatDate(a.at) + '</time></div>').join("") : '<p class="activity-empty">No activity yet. Creating or updating tasks will appear here.</p>';
}
function openDialog() {
  const dialog = document.querySelector("#task-dialog");
  document.querySelector("#task-form").reset();
  dialog.showModal();
  document.querySelector("#task-title").focus();
}
function createTask(event) {
  event.preventDefault();
  const title = document.querySelector("#task-title").value.trim();
  const description = document.querySelector("#task-description").value.trim();
  if (!title) return;
  const now = new Date().toISOString();
  const task = {id: (globalThis.crypto && crypto.randomUUID) ? crypto.randomUUID() : ("task-" + Date.now() + "-" + Math.random().toString(16).slice(2)), title, description, status:"queued", created_at:now, updated_at:now};
  const all = tasks(); all.push(task); write(STORAGE_KEY, all);
  record('Created task "' + title + '"');
  document.querySelector("#task-dialog").close();
  activeFilter = "all";
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.filter === "all"));
  render();
}
function updateStatus(id, status) {
  if (!statuses.includes(status)) return;
  const all = tasks();
  const task = all.find(t => t.id === id);
  if (!task) return;
  task.status = status; task.updated_at = new Date().toISOString();
  write(STORAGE_KEY, all);
  record('Updated "' + task.title + '" to ' + prettyStatus(status));
  render();
}
document.querySelector("#new-task").addEventListener("click", openDialog);
document.querySelector("#new-task-top").addEventListener("click", openDialog);
document.querySelector("#task-form").addEventListener("submit", createTask);
document.querySelectorAll(".tab").forEach(tab => tab.addEventListener("click", () => {
  activeFilter = tab.dataset.filter;
  document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t === tab));
  render();
}));
document.querySelector("#menu-toggle").addEventListener("click", () => document.querySelector("#sidebar").classList.toggle("open"));
document.querySelectorAll(".nav-item").forEach(link => link.addEventListener("click", () => document.querySelector("#sidebar").classList.remove("open")));
render();
