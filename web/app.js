const STORAGE_KEY = "saqlain-ai-cloud-os.tasks.v1";
const ACTIVITY_KEY = "saqlain-ai-cloud-os.activity.v1";
const statuses = ["queued", "running", "waiting_approval", "completed", "failed", "cancelled"];
let activeFilter = "all";
let workspaceTasks = [];
let taskApiReady = false;

function read(key, fallback) {
  try { const value = JSON.parse(localStorage.getItem(key)); return Array.isArray(value) ? value : fallback; }
  catch { return fallback; }
}
function write(key, value) { localStorage.setItem(key, JSON.stringify(value)); }
async function apiRequest(path, options = {}) {
  const response = await fetch(path, {credentials:"same-origin", cache:"no-store", ...options,
    headers: {"Accept":"application/json", ...(options.body ? {"Content-Type":"application/json"} : {}), ...(options.headers || {})}});
  let body = {};
  try { body = await response.json(); } catch {}
  if (!response.ok || body.ok === false) throw new Error(body.error || "workspace_api_unavailable");
  return body;
}
function setWorkspaceConnection(connected, message) {
  taskApiReady = connected;
  document.querySelectorAll("#task-form input, #task-form textarea, #task-form button.primary-btn").forEach(node => { node.disabled = !connected; });
  document.querySelectorAll("#task-list select[data-task-id]").forEach(node => { node.disabled = !connected; });
  const badge = document.querySelector(".mode-pill");
  if (badge) badge.textContent = connected ? "CLOUD WORKSPACE" : "API UNAVAILABLE";
  const label = document.querySelector(".connection b");
  const detail = document.querySelector(".connection small");
  if (label) label.textContent = connected ? "Connected workspace" : "Backend unavailable";
  if (detail) detail.textContent = connected ? "Server-saved tasks" : "Not connected";
  const notice = document.querySelector(".notice");
  if (notice) {
    notice.querySelector("b").textContent = connected ? "Cloud workspace connected" : "Cloud workspace unavailable";
    notice.querySelector("p").textContent = message;
  }
}
function tasks() { return workspaceTasks; }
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
  document.querySelectorAll("#task-form input, #task-form textarea, #task-form button.primary-btn, #task-list select[data-task-id]").forEach(node => { node.disabled = !taskApiReady; });
}
function openDialog() {
  const dialog = document.querySelector("#task-dialog");
  document.querySelector("#task-form").reset();
  dialog.showModal();
  document.querySelector("#task-title").focus();
}
async function createTask(event) {
  event.preventDefault();
  if (!taskApiReady) {
    setWorkspaceConnection(false, "Tasks cannot be saved until the secure backend session is available. No local-only task is being created.");
    return;
  }
  const title = document.querySelector("#task-title").value.trim();
  const description = document.querySelector("#task-description").value.trim();
  if (!title) return;
  try {
    const response = await apiRequest("/tasks", {
      method:"POST", body:JSON.stringify({title, description})
    });
    const task = response.task;
    workspaceTasks = [task, ...workspaceTasks.filter(item => item.id !== task.id)];
    record('Created task "' + task.title + '"');
    document.querySelector("#task-dialog").close();
    activeFilter = "all";
    document.querySelectorAll(".tab").forEach(t => t.classList.toggle("active", t.dataset.filter === "all"));
    render();
  } catch {
    setWorkspaceConnection(false, "The task could not be saved. Check the secure backend session and try again.");
  }
}

async function updateStatus(id, status) {
  if (!statuses.includes(status) || !taskApiReady) return;
  const task = workspaceTasks.find(t => t.id === id);
  if (!task) return;
  try {
    const response = await apiRequest("/tasks/" + encodeURIComponent(id) + "/status", {
      method:"PATCH", body:JSON.stringify({status})
    });
    workspaceTasks = workspaceTasks.map(item => item.id === id ? response.task : item);
    record('Updated "' + task.title + '" to ' + prettyStatus(status));
    render();
  } catch {
    setWorkspaceConnection(false, "Task status could not be updated. The server remains the source of truth; refresh after reconnecting.");
    await loadTasks();
  }
}
async function loadTasks() {
  try {
    const response = await apiRequest("/tasks");
    workspaceTasks = Array.isArray(response.tasks) ? response.tasks : [];
    setWorkspaceConnection(true, "Tasks are loaded from the authenticated workspace API and saved on the server.");
    render();
  } catch {
    workspaceTasks = [];
    setWorkspaceConnection(false, "The secure task API is not reachable. Configure a same-origin authenticated session/proxy; no bearer token is stored in this browser.");
    render();
  }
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

const MONITOR_INTERVAL_MS = 10000;
function setText(selector, value) {
  const node = document.querySelector(selector);
  if (node) node.textContent = value;
}
async function fetchMonitor(path) {
  const response = await fetch(path, {
    method: "GET", credentials: "same-origin",
    headers: {"Accept": "application/json"}, cache: "no-store"
  });
  if (!response.ok) throw new Error("monitor_endpoint_unavailable");
  return response.json();
}
function renderRecentJobs(jobs) {
  const target = document.querySelector("#recent-jobs");
  if (!target) return;
  if (!jobs.length) {
    target.innerHTML = "<span>No jobs recorded yet.</span>";
    return;
  }
  target.innerHTML = jobs.slice(0, 5).map(job =>
    '<div class="recent-job"><span>' + escapeHTML(job.agent_id || "Agent") +
    '</span><b class="job-state ' + escapeHTML(job.status) + '">' +
    escapeHTML(prettyStatus(job.status)) + '</b><small>' +
    escapeHTML(String(job.id || "").slice(0, 8)) + ' · ' + escapeHTML(formatDate(job.updated_at)) +
    '</small></div>'
  ).join("");
}
async function refreshMonitoring() {
  try {
    const [workerResponse, queueResponse] = await Promise.all([
      fetchMonitor("/worker/health"), fetchMonitor("/jobs/summary")
    ]);
    if (!workerResponse.ok || !queueResponse.ok) throw new Error("monitor_unavailable");
    const worker = workerResponse.worker || {};
    const queue = queueResponse.queue || {};
    const counts = queue.counts || {};
    setText("#worker-state", worker.state || "Unknown");
    setText("#queue-queued", counts.queued ?? 0);
    setText("#queue-running", counts.running ?? 0);
    setText("#queue-failed", counts.failed ?? 0);
    setText("#queue-completed", counts.completed ?? 0);
    setText("#monitor-updated", "Updated " + new Date().toLocaleTimeString());
    setText("#monitor-message", "Queue snapshot: " + (queue.total ?? 0) +
      " total jobs · " + (worker.polls ?? 0) + " worker polls · " +
      (worker.worker_errors ?? 0) + " worker errors.");
    renderRecentJobs(queue.recent || []);
    const badge = document.querySelector("#runtime-status");
    if (badge) {
      badge.textContent = "CONNECTED";
      badge.classList.remove("offline");
      badge.classList.add("online");
    }
  } catch {
    setText("#worker-state", "Unavailable");
    setText("#monitor-updated", "Backend not reachable");
    setText("#monitor-message", "This preview cannot reach the authenticated monitoring API. A secure same-origin backend session/proxy is required; no API token is stored in this browser.");
    const badge = document.querySelector("#runtime-status");
    if (badge) {
      badge.textContent = "NOT CONNECTED";
      badge.classList.remove("online");
      badge.classList.add("offline");
    }
  }
}

render();
loadTasks();
refreshMonitoring();
window.setInterval(refreshMonitoring, MONITOR_INTERVAL_MS);
window.setInterval(() => { if (taskApiReady) loadTasks(); }, 15000);


let discoveredVoice = null;
let storyboardProjects = [];
let activeProjectId = null;
let activeSceneIndex = 0;
let draftScenes = [emptyScene()];
function emptyScene() { return {narration:"", visual_prompt:"", duration_seconds:5, asset_ids:[], voice_profile:"", language:"hi-IN", speech_speed:1, delivery_style:""}; }

async function loadSavedVoices() {
  const status = document.querySelector("#voice-status");
  const target = document.querySelector("#saved-voices");
  status.textContent = "Loading saved profiles…";
  try {
    const response = await apiRequest("/video/voices/profiles");
    const profiles = Array.isArray(response.profiles) ? response.profiles : [];
    target.innerHTML = profiles.length ? profiles.map((voice, index) =>
      '<button class="voice-option" type="button" data-voice-kind="profile" data-voice-index="' + index + '">' +
      '<b>' + escapeHTML(voice.name) + '</b><small>' + escapeHTML([voice.language, voice.voice_type].filter(Boolean).join(" · ") || "Saved profile") + '</small></button>'
    ).join("") : '<p>No saved voice profiles found.</p>';
    target.querySelectorAll("[data-voice-index]").forEach(button => button.addEventListener("click", () => showSelectedVoice(profiles[Number(button.dataset.voiceIndex)])));
    status.textContent = profiles.length + " saved profile(s) loaded.";
  } catch {
    target.innerHTML = "<p>Could not load profiles. Check the workspace voice-library configuration.</p>";
    status.textContent = "Voice library unavailable or not configured.";
  }
}

async function fileToBase64(file) {
  const bytes = new Uint8Array(await file.arrayBuffer());
  let binary = "";
  const chunkSize = 0x8000;
  for (let offset = 0; offset < bytes.length; offset += chunkSize) {
    binary += String.fromCharCode(...bytes.subarray(offset, offset + chunkSize));
  }
  return btoa(binary);
}
function supportedAudioMime(file) {
  const allowed = new Set(["audio/wav", "audio/mpeg", "audio/ogg", "audio/mp4"]);
  if (allowed.has(file.type)) return file.type;
  const extension = (file.name.split(".").pop() || "").toLowerCase();
  return ({wav:"audio/wav", mp3:"audio/mpeg", ogg:"audio/ogg", m4a:"audio/mp4"})[extension] || "";
}
async function createMossVoiceProfile() {
  const status = document.querySelector("#voice-create-status");
  const button = document.querySelector("#create-voice-profile");
  const file = document.querySelector("#voice-reference-file").files[0];
  const name = document.querySelector("#voice-profile-name").value.trim();
  const transcript = document.querySelector("#voice-reference-transcript").value.trim();
  const mimeType = file ? supportedAudioMime(file) : "";
  if (!file || !mimeType || !name || !transcript) {
    status.textContent = "Choose a supported WAV/MP3/OGG/M4A sample and enter its name and exact transcript.";
    return;
  }
  if (file.size > 5_000_000) {
    status.textContent = "Reference audio must be 5 MB or smaller.";
    return;
  }
  button.disabled = true;
  status.textContent = "Uploading the private reference sample and creating the voice profile…";
  try {
    const response = await apiRequest("/video/voices/profiles", {
      method: "POST",
      body: JSON.stringify({
        name,
        filename: file.name.replace(/[^A-Za-z0-9._ -]/g, "_").replace(/^[^A-Za-z0-9]+/, "").slice(0, 120) || "voice-reference.wav",
        mime_type: mimeType,
        content_base64: await fileToBase64(file),
        reference_transcript: transcript,
        language: document.querySelector("#voice-profile-language").value.trim(),
        instructions: document.querySelector("#voice-profile-instructions").value.trim()
      })
    });
    document.querySelector("#voice-reference-file").value = "";
    document.querySelector("#voice-reference-transcript").value = "";
    status.textContent = "Saved private MOSS voice profile: " + response.profile.name;
    await loadSavedVoices();
    showSelectedVoice(response.profile);
  } catch (error) {
    status.textContent = "Could not create voice profile: " + error.message;
  } finally {
    button.disabled = false;
  }
}
async function deleteSelectedVoiceProfile() {
  if (!discoveredVoice || discoveredVoice.source !== "moss") return;
  if (!window.confirm("Delete this voice profile? Its reference audio will be retained.")) return;
  const status = document.querySelector("#voice-create-status");
  const button = document.querySelector("#delete-voice-profile");
  button.disabled = true;
  try {
    await apiRequest("/video/voices/profiles/" + encodeURIComponent(discoveredVoice.id), {method:"DELETE"});
    const sceneVoice = document.querySelector("#scene-voice");
    if (sceneVoice && sceneVoice.value === discoveredVoice.id) sceneVoice.value = "";
    discoveredVoice = null;
    document.querySelector("#selected-voice").textContent = "Select a voice to view its details.";
    button.hidden = true;
    status.textContent = "Voice profile deleted. Its reference audio remains in private media storage.";
    await loadSavedVoices();
  } catch (error) {
    status.textContent = "Could not delete profile: " + error.message;
  } finally {
    button.disabled = false;
  }
}
async function loadPresetVoices() {
  const status = document.querySelector("#voice-status");
  const target = document.querySelector("#preset-voices");
  const engine = document.querySelector("#voice-engine").value;
  status.textContent = "Loading " + engine + " presets…";
  try {
    const response = await apiRequest("/video/voices/presets/" + encodeURIComponent(engine));
    const voices = Array.isArray(response.voices) ? response.voices : [];
    target.innerHTML = voices.length ? voices.map((voice, index) =>
      '<button class="voice-option" type="button" data-voice-index="' + index + '">' +
      '<b>' + escapeHTML(voice.name) + '</b><small>' + escapeHTML([voice.gender, voice.language].filter(Boolean).join(" · ") || engine) + '</small></button>'
    ).join("") : "<p>No preset voices are listed for this engine.</p>";
    target.querySelectorAll("[data-voice-index]").forEach(button => button.addEventListener("click", () => showSelectedVoice(voices[Number(button.dataset.voiceIndex)])));
    status.textContent = voices.length + " preset voice(s) loaded.";
  } catch {
    target.innerHTML = "<p>Could not load presets. Check the Voicebox connection.</p>";
    status.textContent = "Voicebox unavailable or not configured.";
  }
}
function showSelectedVoice(voice) {
  discoveredVoice = voice;
  const voiceInput = document.querySelector("#scene-voice");
  if (voiceInput) voiceInput.value = voice.selection_value || voice.name || "";
  const deleteButton = document.querySelector("#delete-voice-profile");
  if (deleteButton) deleteButton.hidden = voice.source !== "moss";
  const target = document.querySelector("#selected-voice");
  const details = [
    ["Name", voice.name], ["Selection value", voice.selection_value],
    ["Language", voice.language], ["Type", voice.voice_type || voice.source],
    ["Engine", voice.engine || voice.preset_engine || voice.default_engine],
    ["Profile ID", voice.id]
  ].filter(([, value]) => value);
  target.innerHTML = "<b>Selected voice</b>" + details.map(([label, value]) =>
    '<div><span>' + escapeHTML(label) + '</span><strong>' + escapeHTML(value) + '</strong></div>'
  ).join("");
}
document.querySelector("#refresh-voices")?.addEventListener("click", loadSavedVoices);
document.querySelector("#load-presets")?.addEventListener("click", loadPresetVoices);
document.querySelector("#create-voice-profile")?.addEventListener("click", createMossVoiceProfile);
document.querySelector("#delete-voice-profile")?.addEventListener("click", deleteSelectedVoiceProfile);


function readSceneEditor() {
  return {
    narration: document.querySelector("#scene-narration").value,
    visual_prompt: document.querySelector("#scene-visual").value,
    duration_seconds: Number(document.querySelector("#scene-duration").value),
    asset_ids: draftScenes[activeSceneIndex]?.asset_ids || [],
    voice_profile: document.querySelector("#scene-voice").value.trim(),
    language: document.querySelector("#scene-language").value.trim(),
    speech_speed: Number(document.querySelector("#scene-speed").value),
    delivery_style: document.querySelector("#scene-delivery").value.trim()
  };
}
function writeSceneEditor(scene) {
  document.querySelector("#scene-narration").value = scene.narration || "";
  document.querySelector("#scene-visual").value = scene.visual_prompt || "";
  document.querySelector("#scene-duration").value = scene.duration_seconds || 5;
  document.querySelector("#scene-voice").value = scene.voice_profile || "";
  document.querySelector("#scene-language").value = scene.language || "hi-IN";
  document.querySelector("#scene-speed").value = scene.speech_speed || 1;
  document.querySelector("#scene-speed-value").textContent = Number(scene.speech_speed || 1).toFixed(2) + "×";
  document.querySelector("#scene-delivery").value = scene.delivery_style || "";
}
function renderSceneTabs() {
  document.querySelector("#editor-scene-count").textContent = draftScenes.length + (draftScenes.length === 1 ? " scene" : " scenes");
  document.querySelector("#add-scene").textContent = "＋ Add scene";
  const list = document.querySelector("#project-list");
  const projectRows = storyboardProjects.map(project =>
    '<button type="button" class="project-option ' + (project.id === activeProjectId ? "active" : "") + '" data-project-id="' + escapeHTML(project.id) + '"><b>' + escapeHTML(project.title) + '</b><small>' + escapeHTML(project.scenes.length + " scenes · " + project.aspect_ratio) + '</small></button>'
  ).join("");
  const sceneRows = draftScenes.map((scene, index) =>
    '<button type="button" class="scene-tab ' + (index === activeSceneIndex ? "active" : "") + '" data-scene-index="' + index + '">Scene ' + (index + 1) + (scene.voice_profile ? " · " + escapeHTML(scene.voice_profile) : "") + '</button>'
  ).join("");
  list.innerHTML = (projectRows || "<p>No saved storyboards yet.</p>") + '<div class="scene-tab-list">' + sceneRows + '</div>';
  list.querySelectorAll("[data-project-id]").forEach(button => button.addEventListener("click", () => openStoryboard(button.dataset.projectId)));
  list.querySelectorAll("[data-scene-index]").forEach(button => button.addEventListener("click", () => {
    draftScenes[activeSceneIndex] = readSceneEditor();
    activeSceneIndex = Number(button.dataset.sceneIndex);
    writeSceneEditor(draftScenes[activeSceneIndex]);
    renderSceneTabs();
  }));
}
async function loadStoryboards() {
  const status = document.querySelector("#storyboard-status");
  try {
    const response = await apiRequest("/video/projects");
    storyboardProjects = Array.isArray(response.projects) ? response.projects : [];
    renderSceneTabs();
    status.textContent = storyboardProjects.length + " storyboard(s) loaded from your account.";
  } catch {
    storyboardProjects = [];
    renderSceneTabs();
    status.textContent = "Storyboard API unavailable. Connect the authenticated backend with a VideoProjectStore.";
  }
}
function openStoryboard(id) {
  const project = storyboardProjects.find(item => item.id === id);
  if (!project) return;
  activeProjectId = id;
  draftScenes = project.scenes.map(scene => ({...scene}));
  activeSceneIndex = 0;
  document.querySelector("#project-title").value = project.title;
  document.querySelector("#project-ratio").value = project.aspect_ratio;
  document.querySelector("#editor-mode").textContent = "Editing storyboard";
  writeSceneEditor(draftScenes[0] || emptyScene());
  renderSceneTabs();
}
async function saveStoryboard() {
  draftScenes[activeSceneIndex] = readSceneEditor();
  const title = document.querySelector("#project-title").value.trim();
  const aspect_ratio = document.querySelector("#project-ratio").value;
  if (!title || !draftScenes.length) {
    document.querySelector("#storyboard-status").textContent = "Add a project title and at least one scene.";
    return;
  }
  const payload = {title, aspect_ratio, scenes:draftScenes};
  const path = activeProjectId ? "/video/projects/" + encodeURIComponent(activeProjectId) : "/video/projects";
  try {
    const response = await apiRequest(path, {method:activeProjectId ? "PUT" : "POST", body:JSON.stringify(payload)});
    const project = response.project;
    activeProjectId = project.id;
    storyboardProjects = [project, ...storyboardProjects.filter(row => row.id !== project.id)];
    document.querySelector("#editor-mode").textContent = "Editing storyboard";
    document.querySelector("#storyboard-status").textContent = "Saved securely. " + project.scenes.length + " scene(s), " + project.total_duration_seconds + " seconds planned.";
    renderSceneTabs();
  } catch {
    document.querySelector("#storyboard-status").textContent = "Save failed. Check backend connection and scene fields; no local-only copy was created.";
  }
}
document.querySelector("#refresh-projects")?.addEventListener("click", loadStoryboards);
document.querySelector("#save-storyboard")?.addEventListener("click", saveStoryboard);
document.querySelector("#add-scene")?.addEventListener("click", () => {
  draftScenes[activeSceneIndex] = readSceneEditor();
  draftScenes.push(emptyScene());
  activeSceneIndex = draftScenes.length - 1;
  writeSceneEditor(draftScenes[activeSceneIndex]);
  renderSceneTabs();
});
document.querySelector("#scene-speed")?.addEventListener("input", event => {
  document.querySelector("#scene-speed-value").textContent = Number(event.target.value).toFixed(2) + "×";
});
loadStoryboards();

async function queueSceneImageGeneration() {
  const button = document.querySelector("#generate-scene-image");
  const status = document.querySelector("#image-generation-status");
  if (!activeProjectId) {
    status.textContent = "Save this storyboard before generating a scene image.";
    return;
  }
  draftScenes[activeSceneIndex] = readSceneEditor();
  const scene = draftScenes[activeSceneIndex];
  if (!scene.visual_prompt?.trim()) {
    status.textContent = "Add a visual prompt to this scene first.";
    return;
  }
  button.disabled = true;
  status.textContent = "Saving storyboard and queueing local image generation…";
  try {
    const saved = await apiRequest("/video/projects/" + encodeURIComponent(activeProjectId), {
      method:"PUT",
      body:JSON.stringify({
        title:document.querySelector("#project-title").value.trim(),
        aspect_ratio:document.querySelector("#project-ratio").value,
        scenes:draftScenes
      })
    });
    storyboardProjects = [saved.project, ...storyboardProjects.filter(row => row.id !== activeProjectId)];
    const sceneNumber = activeSceneIndex + 1;
    const queued = await apiRequest(
      "/video/projects/" + encodeURIComponent(activeProjectId) + "/scenes/" + sceneNumber + "/image",
      {method:"POST", body:JSON.stringify({prompt_override:scene.visual_prompt})}
    );
    status.textContent = "Image job queued: " + queued.job.id.slice(0, 8) + ". Generation runs on the private ComfyUI worker.";
    await watchImageGenerationJob(queued.job.id, activeProjectId, sceneNumber);
  } catch (error) {
    const reason = String(error.message || "");
    status.textContent = reason.includes("image_generation_not_configured")
      ? "Image generation is disabled. Enable SAQLAIN_IMAGE_ENABLED and configure a trusted ComfyUI workflow on the API and worker."
      : "Image generation could not be queued: " + (reason || "workspace API unavailable");
  } finally {
    button.disabled = false;
  }
}
document.querySelector("#generate-scene-image")?.addEventListener("click", queueSceneImageGeneration);

async function watchImageGenerationJob(jobId, projectId, sceneNumber) {
  const target = document.querySelector("#image-generation-status");
  for (let attempt = 0; attempt < 180; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 5000));
    try {
      const response = await apiRequest("/jobs/" + encodeURIComponent(jobId));
      const job = response.job;
      target.textContent = "Image job " + job.status + " · attempt " + job.attempts + "/" + job.max_attempts;
      if (job.status === "completed") {
        const projectResponse = await apiRequest("/video/projects/" + encodeURIComponent(projectId));
        const project = projectResponse.project;
        storyboardProjects = [project, ...storyboardProjects.filter(row => row.id !== project.id)];
        draftScenes = project.scenes.map(scene => ({...scene}));
        activeSceneIndex = Math.min(sceneNumber - 1, draftScenes.length - 1);
        writeSceneEditor(draftScenes[activeSceneIndex] || emptyScene());
        renderSceneTabs();
        await loadMediaAssets();
        const generatedAssetId = project.scenes[sceneNumber - 1]?.asset_ids?.[0];
        if (generatedAssetId) await previewMediaAsset(generatedAssetId);
        target.textContent = "Scene " + sceneNumber + " image generated and attached to the storyboard.";
        return;
      }
      if (job.status === "failed" || job.status === "cancelled") {
        target.textContent += job.last_error ? " · " + job.last_error : "";
        return;
      }
    } catch {
      target.textContent = "Could not refresh image job status. Reconnect to the workspace.";
      return;
    }
  }
  target.textContent = "Image generation is still queued or running. Refresh later to check the job.";
}

document.querySelector("#queue-render")?.addEventListener("click", async () => {
  if (!activeProjectId) {
    document.querySelector("#storyboard-status").textContent = "Save this storyboard before requesting a render.";
    return;
  }
  draftScenes[activeSceneIndex] = readSceneEditor();
  const saveResponse = await (async () => {
    try {
      return await apiRequest("/video/projects/" + encodeURIComponent(activeProjectId), {
        method:"PUT",
        body:JSON.stringify({title:document.querySelector("#project-title").value.trim(),
          aspect_ratio:document.querySelector("#project-ratio").value, scenes:draftScenes})
      });
    } catch { return null; }
  })();
  if (!saveResponse) {
    document.querySelector("#storyboard-status").textContent = "Save failed. Render was not queued.";
    return;
  }
  storyboardProjects = [saveResponse.project, ...storyboardProjects.filter(row => row.id !== activeProjectId)];
  try {
    const queued = await apiRequest("/video/projects/" + encodeURIComponent(activeProjectId) + "/render", {
      method:"POST", body:JSON.stringify({budget:{preset:"draft",width:720,height:1280,fps:24}})
    });
    document.querySelector("#storyboard-status").textContent = "Render job queued: " + queued.job.id.slice(0,8) + ". The trusted video worker will process it.";
    renderSceneTabs();
    watchRenderJob(queued.job.id, activeProjectId);
  } catch (error) {
    document.querySelector("#storyboard-status").textContent =
      "Storyboard saved, but render enqueue failed. Check the authenticated API and trusted worker configuration.";
  }
});

async function watchRenderJob(jobId, projectId) {
  const target = document.querySelector("#render-job-status");
  target.textContent = "Waiting for the worker…";
  for (let attempt = 0; attempt < 60; attempt++) {
    await new Promise(resolve => setTimeout(resolve, 5000));
    try {
      const response = await apiRequest("/jobs/" + encodeURIComponent(jobId));
      const job = response.job;
      target.textContent = "Render job " + job.status + " · attempt " + job.attempts + "/" + job.max_attempts;
      if (job.status === "completed") {
        await loadRenderOutputs(projectId);
        return;
      }
      if (job.status === "failed" || job.status === "cancelled") {
        target.textContent += job.last_error ? " · " + job.last_error : "";
        return;
      }
    } catch {
      target.textContent = "Could not refresh render job status. Reconnect to the workspace.";
      return;
    }
  }
  target.textContent = "Render is still queued or running. Refresh the project later to check its status.";
}
async function loadRenderOutputs(projectId) {
  const target = document.querySelector("#render-outputs");
  try {
    const response = await apiRequest("/video/outputs");
    const outputs = (response.outputs || []).filter(row => row.project_id === projectId);
    target.innerHTML = outputs.length ? "<b>Completed exports</b>" + outputs.map(output => {
      const contentUrl = "/video/outputs/" + encodeURIComponent(output.id) + "/preview";
      const preview = output.mime_type.startsWith("video/")
        ? '<video class="render-output-video" controls playsinline preload="metadata" src="' + contentUrl + '" aria-label="Preview ' + escapeHTML(output.filename) + '"></video>'
        : "";
      return '<article class="render-output-card">' + preview +
        '<a class="output-download" href="/video/outputs/' + encodeURIComponent(output.id) + '/download">' +
        escapeHTML(output.filename) + ' · ' + escapeHTML((output.size_bytes / 1048576).toFixed(1)) + ' MB · Download</a></article>';
    }).join("") : "";
  } catch {
    target.textContent = "Output listing is unavailable.";
  }
}


function mediaMimeType(file) {
  const allowed = new Set([
    "image/jpeg", "image/png", "image/webp", "image/gif",
    "audio/mpeg", "audio/wav", "audio/ogg", "audio/mp4",
    "video/mp4", "video/webm"
  ]);
  if (allowed.has(file.type)) return file.type;
  const extension = (file.name.split(".").pop() || "").toLowerCase();
  return ({
    jpg:"image/jpeg", jpeg:"image/jpeg", png:"image/png", webp:"image/webp", gif:"image/gif",
    mp3:"audio/mpeg", wav:"audio/wav", ogg:"audio/ogg", m4a:"audio/mp4",
    mp4:"video/mp4", webm:"video/webm"
  })[extension] || "";
}
function formatBytes(value) {
  const bytes = Number(value) || 0;
  if (bytes < 1024) return bytes + " B";
  if (bytes < 1048576) return (bytes / 1024).toFixed(1) + " KB";
  if (bytes < 1073741824) return (bytes / 1048576).toFixed(1) + " MB";
  return (bytes / 1073741824).toFixed(2) + " GB";
}
async function loadMediaAssets() {
  const target = document.querySelector("#media-assets");
  const status = document.querySelector("#media-upload-status");
  if (!target) return;
  try {
    const response = await apiRequest("/media/assets");
    const assets = Array.isArray(response.assets) ? response.assets : [];
    target.innerHTML = assets.length ? assets.map(asset =>
      '<article class="media-asset-card"><div class="media-asset-icon">' +
      (asset.mime_type.startsWith("image/") ? "▧" : asset.mime_type.startsWith("video/") ? "▶" : "♫") +
      '</div><div class="media-asset-info"><b>' + escapeHTML(asset.filename) +
      '</b><small>' + escapeHTML(asset.mime_type) + ' · ' + formatBytes(asset.size_bytes) +
      '</small><code>' + escapeHTML(asset.id) + '</code></div><div class="media-asset-actions">' +
      (asset.mime_type.startsWith("image/") ?
        '<button class="secondary-btn" type="button" data-preview-media="' + escapeHTML(asset.id) + '">Preview</button>' +
        '<button class="secondary-btn" type="button" data-attach-media="' + escapeHTML(asset.id) + '">Attach image</button>' : "") +
      '<button class="secondary-btn" type="button" data-analyze-media="' + escapeHTML(asset.id) + '" data-media-type="' + escapeHTML(asset.mime_type) + '">Analyze</button>' +
      '<button class="secondary-btn" type="button" data-copy-media="' + escapeHTML(asset.id) + '">Copy ID</button></div></article>'
    ).join("") : "<p>No media uploaded yet.</p>";
    target.querySelectorAll("[data-preview-media]").forEach(button => button.addEventListener("click", () =>
      previewMediaAsset(button.dataset.previewMedia, button)));
    target.querySelectorAll("[data-attach-media]").forEach(button => button.addEventListener("click", () => attachMediaToScene(button.dataset.attachMedia)));
    target.querySelectorAll("[data-analyze-media]").forEach(button => button.addEventListener("click", () =>
      analyzeMediaAsset(button.dataset.analyzeMedia, button.dataset.mediaType, button)));
    target.querySelectorAll("[data-copy-media]").forEach(button => button.addEventListener("click", async () => {
      try {
        await navigator.clipboard.writeText(button.dataset.copyMedia);
        status.textContent = "Asset ID copied. Use the matching Hermes image/audio/video analysis tool.";
      } catch {
        status.textContent = "Asset ID: " + button.dataset.copyMedia;
      }
    }));
    if (status && !status.textContent.startsWith("Uploaded")) {
      status.textContent = assets.length + " private asset(s) loaded. Use Analyze to run an enabled local model, or copy an ID for Hermes.";
    }
  } catch {
    target.innerHTML = "<p>Media library unavailable. Inject a MediaAssetStore into the authenticated workspace API.</p>";
    if (status) status.textContent = "Could not load private media metadata.";
  }
}
let activeMediaPreviewUrl = null;
async function previewMediaAsset(assetId, button) {
  const panel = document.querySelector("#media-preview-panel");
  if (!panel) return;
  if (button) button.disabled = true;
  panel.textContent = "Loading private image preview…";
  try {
    const response = await fetch(
      "/media/assets/" + encodeURIComponent(assetId) + "/preview",
      {credentials:"same-origin", cache:"no-store", headers:{"Accept":"image/*"}}
    );
    if (!response.ok) {
      let detail = {};
      try { detail = await response.json(); } catch {}
      throw new Error(detail.error || "image_preview_unavailable");
    }
    const blob = await response.blob();
    if (!blob.type.startsWith("image/")) throw new Error("unsupported_preview_type");
    if (activeMediaPreviewUrl) URL.revokeObjectURL(activeMediaPreviewUrl);
    activeMediaPreviewUrl = URL.createObjectURL(blob);
    const image = document.createElement("img");
    image.src = activeMediaPreviewUrl;
    image.alt = "Private media preview";
    image.loading = "lazy";
    image.decoding = "async";
    panel.replaceChildren(image);
  } catch (error) {
    panel.textContent = "Preview unavailable: " + String(error.message || "workspace_api_unavailable");
  } finally {
    if (button) button.disabled = false;
  }
}

async function analyzeMediaAsset(assetId, mimeType, button) {
  const panel = document.querySelector("#media-analysis-result");
  const prompt = document.querySelector("#media-analysis-prompt")?.value?.trim() || "";
  const mode = mimeType.startsWith("audio/") ?
    (document.querySelector("#media-audio-mode")?.value || "transcribe") : "auto";
  if (!panel) return;
  if (button) button.disabled = true;
  panel.innerHTML = "<p>Sending private media to the configured local model. This may take a while for long audio or video…</p>";
  try {
    const result = await apiRequest("/media/assets/" + encodeURIComponent(assetId) + "/analyze", {
      method: "POST",
      body: JSON.stringify({prompt, mode})
    });
    const transcript = result.transcript ?
      '<section><b>Transcript</b><p>' + escapeHTML(result.transcript) + '</p></section>' : "";
    const warnings = Array.isArray(result.warnings) && result.warnings.length ?
      '<small class="media-analysis-warning">' + escapeHTML(result.warnings.join(" · ")) + '</small>' : "";
    panel.innerHTML = '<article class="media-analysis-card"><header><b>' +
      escapeHTML(result.provider_id) + '</b><span>' + escapeHTML(result.model_id) +
      '</span></header><section><b>Analysis</b><p>' + escapeHTML(result.analysis) +
      '</p></section>' + transcript + warnings + '</article>';
  } catch (error) {
    panel.innerHTML = '<p class="media-analysis-error">Analysis unavailable: ' +
      escapeHTML(error.message || "local_model_unavailable") +
      '. Enable a compatible local model in the worker environment and ensure it is reachable on loopback.</p>';
  } finally {
    if (button) button.disabled = false;
  }
}
function attachMediaToScene(assetId) {
  draftScenes[activeSceneIndex] = readSceneEditor();
  const scene = draftScenes[activeSceneIndex];
  scene.asset_ids = Array.from(new Set([...(scene.asset_ids || []), assetId]));
  renderSceneTabs();
  document.querySelector("#media-upload-status").textContent = "Image attached to scene " + (activeSceneIndex + 1) + ". Save the storyboard to persist it.";
}
async function uploadMediaAsset() {
  const input = document.querySelector("#media-file");
  const status = document.querySelector("#media-upload-status");
  const button = document.querySelector("#upload-media");
  const file = input?.files?.[0];
  if (!file) {
    status.textContent = "Choose a file first.";
    return;
  }
  const mimeType = mediaMimeType(file);
  if (!mimeType) {
    status.textContent = "Unsupported file type. Choose JPEG, PNG, WebP, GIF, MP3, WAV, OGG, M4A, MP4 or WebM.";
    return;
  }
  button.disabled = true;
  status.textContent = "Uploading " + file.name + " (" + formatBytes(file.size) + ") directly to private storage…";
  try {
    const response = await fetch("/media/assets", {
      method: "POST",
      credentials: "same-origin",
      cache: "no-store",
      headers: {
        "Content-Type": mimeType,
        "X-Filename": encodeURIComponent(file.name)
      },
      body: file
    });
    let body = {};
    try { body = await response.json(); } catch {}
    if (!response.ok || body.ok === false) throw new Error(body.error || "media_upload_failed");
    input.value = "";
    status.textContent = "Uploaded " + body.asset.filename + " · " + formatBytes(body.asset.size_bytes) + ".";
    await loadMediaAssets();
  } catch (error) {
    status.textContent = "Upload failed: " + String(error.message || "workspace_api_unavailable") +
      ". Check the authenticated backend and its reverse-proxy upload limit.";
  } finally {
    button.disabled = false;
  }
}
document.querySelector("#upload-media")?.addEventListener("click", uploadMediaAsset);
document.querySelector("#refresh-media")?.addEventListener("click", loadMediaAssets);
loadMediaAssets();
