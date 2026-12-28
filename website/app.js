const $ = (id) => document.getElementById(id);
const promptBox = $("prompt");
const messages = $("messages");
const welcome = $("welcome");
const API_BASE = (window.YN12_API_BASE || "").replace(/\/$/, "");
let mode = "chat";
let conversations = [];
let current = [];
let currentChatId = "";
let attachedFiles = [];
let backendReady = false;
let authenticated = false;
let pythonFrameReady = false;
let pythonRunTimer = null;

async function api(path, options = {}) {
  const response = await fetch(API_BASE + path, {
    credentials: "same-origin",
    ...options,
    headers: { ...(options.body ? { "Content-Type": "application/json" } : {}), ...(options.headers || {}) }
  });
  const data = await response.json().catch(() => ({}));
  if (!response.ok) throw new Error(data.detail || "Request failed (" + response.status + ")");
  return data;
}

async function runJob(path, payload) {
  const queued = await api(path, payload);
  const started = Date.now();
  while (Date.now() - started < 30 * 60 * 1000) {
    await new Promise((resolve) => setTimeout(resolve, 1800));
    const status = await api("/api/jobs/" + encodeURIComponent(queued.job_id));
    if (status.status === "completed") return status.result;
    if (status.status === "failed") throw new Error(status.error || "Background job failed.");
    $("connectionNote").textContent = status.status === "queued" ? "YN-12 job queued..." : "YN-12 is working...";
  }
  throw new Error("This task took too long. Check the saved chat before retrying.");
}

function chatId() {
  if (!currentChatId) {
    const suffix = window.crypto?.randomUUID ? crypto.randomUUID().replaceAll("-", "") : String(Date.now()) + Math.random().toString(36).slice(2);
    currentChatId = "chat_" + suffix.slice(0, 32);
  }
  return currentChatId;
}

function setMode(next) {
  mode = next;
  document.querySelectorAll("[data-mode]").forEach((button) => button.classList.toggle("selected", button.dataset.mode === mode));
  document.querySelectorAll("[data-tool]").forEach((button) => button.classList.toggle("active", button.dataset.tool === mode));
  $("builderPanel").hidden = !["python", "website"].includes(mode);
  $("slatePanel").hidden = mode !== "slate";
  $("comfyPanel").hidden = mode !== "comfyui";
  $("builderTitle").textContent = mode === "website" ? "Website builder" : "Python workspace";
  $("builderEyebrow").textContent = mode === "website" ? "WEBSITE WORKSPACE" : "PYTHON WORKSPACE";
  $("builderTag").textContent = mode === "website" ? "HTML · CSS · JS" : "PYTHON";
  $("builderHelp").textContent = mode === "website"
    ? "Describe the site you want YN-12 to create. Edit the HTML below, preview it in an isolated frame, and download the file."
    : "Ask YN-12 to write Python, edit it below, and run it locally in a browser WebAssembly sandbox. It cannot access your server files.";
  $("runCode").hidden = mode !== "python";
  $("previewSite").hidden = mode !== "website";
  $("outputHeading").textContent = mode === "website" ? "BUILD STATUS" : "PYTHON OUTPUT";
  $("sitePreviewWrap").hidden = mode !== "website";
  promptBox.placeholder = mode === "image" ? "Describe the image you want to create..." :
    mode === "video" ? "Describe the video you want to create..." :
    mode === "python" ? "Describe the Python program you want YN-12 to write..." :
    mode === "website" ? "Describe the website you want to build..." :
    "Message YN-12...";
  if (next === "slate") loadSlate();
  if (next === "python" || next === "website") loadWorkspace();
  closeMenu();
}

function renderMessageText(body, text) {
  const source = String(text || "");
  const blocks = source.split(/(```[a-zA-Z0-9_-]*\n[\s\S]*?\n```)/g);
  blocks.forEach((part) => {
    const match = part.match(/^```([a-zA-Z0-9_-]*)\n([\s\S]*?)\n```$/);
    if (match) {
      const pre = document.createElement("pre");
      pre.className = "chat-code";
      const code = document.createElement("code");
      code.textContent = match[2];
      pre.append(code);
      body.append(pre);
    } else if (part) {
      const paragraph = document.createElement("div");
      paragraph.textContent = part;
      body.append(paragraph);
    }
  });
}

function addMedia(body, media, type) {
  (media || []).forEach((item) => {
    if (!item.b64) return;
    const element = document.createElement(type === "image" ? "img" : "video");
    element.className = "chat-attachment";
    element.controls = type === "video";
    element.alt = item.caption || item.filename || "Chat attachment";
    const mime = item.mime || (type === "image" ? "image/jpeg" : "video/mp4");
    element.src = "data:" + mime + ";base64," + item.b64;
    body.append(element);
    const download = document.createElement("a");
    download.className = "media-download";
    download.textContent = "Download " + (type === "image" ? "image" : "video");
    download.href = element.src;
    download.download = item.filename || (type === "image" ? "yn12-image.png" : "yn12-video.mp4");
    body.append(download);
  });
}

function addMessage(role, text, media = {}) {
  const item = document.createElement("div");
  item.className = "message " + role;
  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.textContent = "Y";
  const body = document.createElement("div");
  body.className = "message-content";
  renderMessageText(body, text);
  addMedia(body, media.images, "image");
  addMedia(body, media.videos, "video");
  item.append(avatar, body);
  messages.append(item);
  messages.scrollTop = messages.scrollHeight;
  return body;
}

function showAuth(show) { $("authGate").hidden = !show; }

function setAuthTab(tab) {
  document.querySelectorAll("[data-auth-tab]").forEach((button) => button.classList.toggle("selected", button.dataset.authTab === tab));
  $("loginForm").hidden = tab !== "login";
  $("signupForm").hidden = tab !== "signup";
  $("authMessage").textContent = "";
}

function chatUpdatedAt(chat) {
  if (chat.updated_at) {
    const parsed = new Date(chat.updated_at);
    if (!Number.isNaN(parsed.getTime())) return parsed;
  }
  if (chat.updated) {
    const parsed = new Date(chat.updated);
    if (!Number.isNaN(parsed.getTime())) return parsed;
    const legacy = chat.updated.match(/^([A-Za-z]{3}) (\d{1,2}), (\d{1,2}):(\d{2}) (AM|PM)$/);
    if (legacy) {
      const month = new Date(legacy[1] + " 1, 2000").getMonth();
      let hour = Number(legacy[3]) % 12;
      if (legacy[5] === "PM") hour += 12;
      const date = new Date();
      date.setFullYear(date.getFullYear(), month, Number(legacy[2]));
      date.setHours(hour, Number(legacy[4]), 0, 0);
      return date;
    }
  }
  return new Date(0);
}

function recentGroup(date) {
  const today = new Date();
  const startToday = new Date(today.getFullYear(), today.getMonth(), today.getDate());
  const startDate = new Date(date.getFullYear(), date.getMonth(), date.getDate());
  const days = Math.floor((startToday - startDate) / 86400000);
  if (days <= 0) return "Today";
  if (days === 1) return "Yesterday";
  if (days < 7) return "Previous 7 days";
  return "Earlier";
}

function renderHistory() {
  const root = $("history");
  root.replaceChildren();
  if (!conversations.length) {
    const empty = document.createElement("p");
    empty.className = "empty-history";
    empty.textContent = backendReady && authenticated ? "No saved chats yet." : "Your conversations will appear here.";
    root.append(empty);
    return;
  }

  const sorted = conversations.slice().sort((a, b) => chatUpdatedAt(b) - chatUpdatedAt(a));
  let activeGroup = "";
  sorted.forEach((chat) => {
    const updated = chatUpdatedAt(chat);
    const group = recentGroup(updated);
    if (group !== activeGroup) {
      const heading = document.createElement("div");
      heading.className = "history-group";
      heading.textContent = group;
      root.append(heading);
      activeGroup = group;
    }

    const row = document.createElement("div");
    row.className = "history-row" + (chat.id === currentChatId ? " current" : "");
    const open = document.createElement("button");
    open.className = "history-entry";
    open.type = "button";
    open.title = chat.title || "Untitled chat";
    const title = document.createElement("span");
    title.className = "history-title";
    title.textContent = chat.title || "Untitled chat";
    const time = document.createElement("time");
    time.className = "history-time";
    time.dateTime = updated.getTime() ? updated.toISOString() : "";
    time.textContent = updated.getTime()
      ? (group === "Today" ? updated.toLocaleTimeString([], {hour:"numeric", minute:"2-digit"}) : updated.toLocaleDateString([], {month:"short", day:"numeric"}))
      : "";
    open.append(title, time);
    open.onclick = () => loadChat(chat.id);

    const remove = document.createElement("button");
    remove.className = "history-delete";
    remove.type = "button";
    remove.textContent = "×";
    remove.title = "Delete chat";
    remove.setAttribute("aria-label", "Delete chat");
    remove.onclick = async (event) => {
      event.preventDefault();
      event.stopPropagation();
      if (remove.disabled) return;

      const previousChats = conversations.slice();
      remove.disabled = true;
      remove.textContent = "…";
      $("connectionNote").textContent = "Deleting chat…";

      // Update the sidebar immediately; restore it if the server rejects deletion.
      conversations = conversations.filter((item) => item.id !== chat.id);
      renderHistory();
      if (currentChatId === chat.id) newChat();

      try {
        await api("/api/chats/" + encodeURIComponent(chat.id), { method: "DELETE" });
        await loadVault();
        $("connectionNote").textContent = "Chat deleted.";
      } catch (error) {
        conversations = previousChats;
        renderHistory();
        $("connectionNote").textContent = "Could not delete chat: " + error.message;
      }
    };
    row.append(open, remove);
    root.append(row);
  });
}

async function loadVault() {
  const vault = await api("/api/vault");
  conversations = vault.chats || [];
  renderHistory();
  const memoryRoot = $("memoryList");
  memoryRoot.replaceChildren();
  if (!vault.memories.length) {
    const empty = document.createElement("p");
    empty.className = "empty-history";
    empty.textContent = "No saved memories yet.";
    memoryRoot.append(empty);
  }
  vault.memories.forEach((fact) => {
    const row = document.createElement("div");
    row.className = "memory-entry";
    const text = document.createElement("span");
    text.textContent = fact;
    const remove = document.createElement("button");
    remove.textContent = "×";
    remove.title = "Delete memory";
    remove.onclick = async () => {
      try {
        await api("/api/memories", { method: "DELETE", body: JSON.stringify({ fact }) });
        await loadVault();
      } catch (error) { $("connectionNote").textContent = error.message; }
    };
    row.append(text, remove);
    memoryRoot.append(row);
  });
}

async function loadChat(id) {
  try {
    const chat = await api("/api/chats/" + encodeURIComponent(id));
    currentChatId = id;
    renderHistory();
    current = chat.messages || [];
    messages.replaceChildren();
    welcome.hidden = true;
    current.forEach((message) => addMessage(message.role, message.content, message));
    $("slateTitle").value = chat.slate_title || "Untitled Document";
    $("slateContent").value = chat.slate_content || "";
    $("codeEditor").value = chat.workspace_code || "";
    setMode(chat.workspace_kind || "chat");
    closeMenu();
  } catch (error) { $("connectionNote").textContent = error.message; }
}

function newChat() {
  current = [];
  currentChatId = "";
  renderHistory();
  messages.replaceChildren();
  welcome.hidden = false;
  promptBox.value = "";
  attachedFiles = [];
  $("fileInput").value = "";
  $("fileNames")?.remove();
  $("codeEditor").value = "";
  $("codeOutput").textContent = "Your program output will appear here.";
  $("slateTitle").value = "Untitled Document";
  $("slateContent").value = "";
  setMode("chat");
  promptBox.focus();
}

async function fileToPayload(file) {
  if (file.size > 20 * 1024 * 1024) throw new Error(file.name + " is larger than 20 MB.");
  const dataUrl = await new Promise((resolve, reject) => {
    const reader = new FileReader();
    reader.onload = () => resolve(reader.result);
    reader.onerror = () => reject(new Error("Could not read " + file.name));
    reader.readAsDataURL(file);
  });
  return { name: file.name, mime: file.type || "application/octet-stream", b64: String(dataUrl).split(",")[1] || "" };
}

function extractCode(reply, kind) {
  const blocks = [...String(reply).matchAll(/```(?:[a-zA-Z0-9_-]+)?\s*\n([\s\S]*?)\n```/g)];
  if (blocks.length) return blocks[0][1];
  return String(reply).trim();
}

async function send() {
  const text = promptBox.value.trim();
  if (!text && !attachedFiles.length) return;
  if (!backendReady || !authenticated) {
    addMessage("assistant", "Please connect the YN-12 API and sign in before sending a request.");
    return;
  }
  const activeMode = mode;
  const userText = text || "Please analyse the attached file(s).";
  welcome.hidden = true;
  const userAttachments = attachedFiles.slice();
  promptBox.value = "";
  promptBox.style.height = "auto";
  attachedFiles = [];
  $("fileInput").value = "";
  $("fileNames")?.remove();
  const userMessage = { role: "user", content: userText, images: [], videos: [] };
  current.push(userMessage);
  addMessage("user", userText);
  const sendButton = $("send");
  sendButton.disabled = true;
  $("connectionNote").textContent = "YN-12 is working...";
  try {
    const attachments = [];
    for (const file of userAttachments) attachments.push(await fileToPayload(file));
    const userMedia = attachments.filter((item) => item.mime.startsWith("image/")).map((item) => ({
      b64: item.b64, mime: item.mime, caption: item.name, filename: item.name
    }));
    if (userMedia.length) {
      userMessage.images = userMedia;
      const last = messages.lastElementChild?.querySelector(".message-content");
      if (last) addMedia(last, userMedia, "image");
    }
    const result = await runJob("/api/chat/jobs", {
      method: "POST",
      body: JSON.stringify({ chat_id: chatId(), prompt: userText, mode: activeMode, attachments })
    });
    const assistantMessage = {
      role: "assistant",
      content: result.reply || "",
      tools: result.tools || [],
      images: result.images || [],
      videos: result.videos || []
    };
    current.push(assistantMessage);
    addMessage("assistant", assistantMessage.content, assistantMessage);
    if (activeMode === "python" || activeMode === "website") {
      const code = extractCode(result.reply || "", activeMode);
      $("codeEditor").value = code;
      $("codeOutput").textContent = activeMode === "website" ? "Code generated. Select Preview website to render it." : "Code generated. Select Run Python to execute it in the browser sandbox.";
      await saveWorkspace();
    }
    if (result.slate_content) {
      $("slateTitle").value = result.slate_title || "Untitled Document";
      $("slateContent").value = result.slate_content;
    }
    await loadVault();
    $("connectionNote").textContent = result.tools?.length ? "Completed · " + result.tools.join(", ") : "Saved to your YN-12 chat history.";
  } catch (error) {
    addMessage("assistant", "Request failed: " + error.message);
    $("connectionNote").textContent = error.message;
  } finally {
    sendButton.disabled = false;
  }
}

async function loadWorkspace() {
  if (!authenticated || !currentChatId) return;
  try {
    const result = await api("/api/workspaces/" + encodeURIComponent(currentChatId));
    if (result.kind === mode) $("codeEditor").value = result.code || "";
  } catch (error) { $("connectionNote").textContent = error.message; }
}

async function saveWorkspace() {
  if (!authenticated || !currentChatId || !["python", "website"].includes(mode)) return;
  try {
    await api("/api/workspaces/" + encodeURIComponent(currentChatId), {
      method: "PUT",
      body: JSON.stringify({ kind: mode, code: $("codeEditor").value })
    });
    $("codeOutput").textContent = "Saved to this chat.";
  } catch (error) { $("codeOutput").textContent = "Could not save: " + error.message; }
}

function createPythonSandbox() {
  const frame = $("pythonSandbox");
  pythonFrameReady = false;
  frame.srcdoc = `<!doctype html><html><body><script src="https://cdn.jsdelivr.net/pyodide/v0.27.7/full/pyodide.js"><\/script><script>
    let runtime;
    async function boot() {
      try {
        runtime = await loadPyodide();
        parent.postMessage({type:"yn12-python-ready"}, "*");
      } catch (error) {
        parent.postMessage({type:"yn12-python-error", output:String(error)}, "*");
      }
    }
    window.addEventListener("message", async (event) => {
      if (event.data?.type !== "yn12-python-run" || !runtime) return;
      let output = "";
      runtime.setStdout({batched: (text) => { output += text; }});
      runtime.setStderr({batched: (text) => { output += text; }});
      try {
        const result = await runtime.runPythonAsync(event.data.code);
        if (result !== undefined) output += String(result);
        parent.postMessage({type:"yn12-python-result", output:output || "Program finished with no output."}, "*");
      } catch (error) {
        parent.postMessage({type:"yn12-python-result", output:output + String(error)}, "*");
      }
    });
    boot();
  <\/script></body></html>`;
}

function runPython() {
  const code = $("codeEditor").value;
  if (!code.trim()) { $("codeOutput").textContent = "Write or generate Python code first."; return; }
  $("runCode").disabled = true;
  $("codeOutput").textContent = "Starting Python runtime...";
  const frame = $("pythonSandbox");
  if (!frame.srcdoc) createPythonSandbox();
  const sendRun = () => {
    $("codeOutput").textContent = "Running Python...";
    frame.contentWindow.postMessage({type:"yn12-python-run", code}, "*");
    clearTimeout(pythonRunTimer);
    pythonRunTimer = setTimeout(() => {
      $("codeOutput").textContent = "Execution stopped after 15 seconds. Check for an infinite loop or reduce the workload.";
      $("runCode").disabled = false;
      createPythonSandbox();
    }, 15000);
  };
  if (pythonFrameReady) sendRun();
  else {
    const waitStarted = Date.now();
    const poll = setInterval(() => {
      if (pythonFrameReady) { clearInterval(poll); sendRun(); }
      else if (Date.now() - waitStarted > 60000) {
        clearInterval(poll);
        $("codeOutput").textContent = "Python runtime could not load. Check your internet connection and try again.";
        $("runCode").disabled = false;
      }
    }, 250);
  }
}

window.addEventListener("message", (event) => {
  if (event.source !== $("pythonSandbox").contentWindow) return;
  if (event.data?.type === "yn12-python-ready") {
    pythonFrameReady = true;
    return;
  }
  if (event.data?.type === "yn12-python-error") {
    $("codeOutput").textContent = event.data.output || "Python runtime failed to load.";
    $("runCode").disabled = false;
    return;
  }
  if (event.data?.type === "yn12-python-result") {
    clearTimeout(pythonRunTimer);
    $("codeOutput").textContent = event.data.output || "Program finished.";
    $("runCode").disabled = false;
  }
});

function previewWebsite() {
  const code = $("codeEditor").value;
  if (!code.trim()) { $("codeOutput").textContent = "Create or paste HTML first."; return; }
  $("sitePreview").srcdoc = code;
  $("sitePreviewWrap").hidden = false;
  $("codeOutput").textContent = "Preview updated in an isolated frame.";
}

function downloadText(filename, content, type) {
  const blob = new Blob([content], {type});
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url;
  link.download = filename;
  link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function loadSlate() {
  if (!authenticated) return;
  chatId();
  try {
    const result = await api("/api/slate/" + encodeURIComponent(currentChatId));
    $("slateTitle").value = result.title || "Untitled Document";
    $("slateContent").value = result.content || "";
    $("slateStatus").textContent = "Slate is ready.";
  } catch (error) { $("slateStatus").textContent = error.message; }
}

async function saveSlate() {
  if (!authenticated) return false;
  try {
    await api("/api/slate/" + encodeURIComponent(chatId()), {
      method: "PUT",
      body: JSON.stringify({title: $("slateTitle").value || "Untitled Document", content: $("slateContent").value})
    });
    $("slateStatus").textContent = "Saved to this chat.";
    await loadVault();
    return true;
  } catch (error) {
    $("slateStatus").textContent = error.message;
    return false;
  }
}

async function downloadEndpoint(path, filename) {
  const response = await fetch(API_BASE + path, {credentials: "same-origin"});
  if (!response.ok) {
    const data = await response.json().catch(() => ({}));
    throw new Error(data.detail || "Export failed.");
  }
  const blob = await response.blob();
  const url = URL.createObjectURL(blob);
  const link = document.createElement("a");
  link.href = url; link.download = filename; link.click();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
}

async function exportSlate(kind) {
  try {
    const saved = await saveSlate();
    if (!saved) throw new Error("Save the Slate document before exporting.");
    if (kind === "google") {
      const result = await api("/api/slate/" + encodeURIComponent(currentChatId) + "/google-docs", {method: "POST"});
      window.open(result.url, "_blank", "noopener");
      $("slateStatus").textContent = "Google Doc created.";
    } else {
      await downloadEndpoint("/api/slate/" + encodeURIComponent(currentChatId) + "/" + kind, "yn12-slate." + kind);
      $("slateStatus").textContent = kind.toUpperCase() + " exported.";
    }
  } catch (error) { $("slateStatus").textContent = error.message; }
}

async function runComfyWorkflow() {
  const file = $("workflowFile").files[0];
  if (!file) { $("comfyOutput").textContent = "Choose a ComfyUI API workflow JSON file first."; return; }
  if (file.size > 1024 * 1024) { $("comfyOutput").textContent = "Workflow JSON must be under 1 MB."; return; }
  const button = $("runWorkflow");
  button.disabled = true;
  $("comfyOutput").textContent = "Sending workflow to ComfyUI...";
  try {
    const workflow = JSON.parse(await file.text());
    const referenceFile = $("workflowImage").files[0];
    const reference = referenceFile ? await fileToPayload(referenceFile) : null;
    const result = await runJob("/api/comfyui/jobs", {
      method: "POST",
      body: JSON.stringify({
        kind: $("comfyKind").value,
        prompt: $("comfyPrompt").value,
        workflow,
        reference_image_b64: reference?.b64 || null
      })
    });
    const container = $("comfyOutput");
    container.replaceChildren();
    const media = document.createElement(result.category === "videos" ? "video" : "img");
    media.controls = result.category === "videos";
    media.alt = result.filename;
    media.src = "data:" + result.media_type + ";base64," + result.b64;
    container.append(media);
    const link = document.createElement("a");
    link.className = "media-download";
    link.href = media.src;
    link.download = result.filename || "yn12-comfy-output";
    link.textContent = "Download output";
    container.append(link);
    const mediaRecord = {b64: result.b64, mime: result.media_type, caption: $("comfyPrompt").value, filename: result.filename};
    const userMessage = {role:"user", content:"ComfyUI workflow: " + $("comfyPrompt").value, images:[], videos:[]};
    const assistantMessage = {role:"assistant", content:"ComfyUI workflow completed.", images:result.category === "videos" ? [] : [mediaRecord], videos:result.category === "videos" ? [mediaRecord] : []};
    current.push(userMessage, assistantMessage);
    addMessage("user", userMessage.content);
    addMessage("assistant", assistantMessage.content, assistantMessage);
    await api("/api/chats/" + encodeURIComponent(chatId()), {
      method:"POST",
      body:JSON.stringify({messages:current.slice(-100), slate_title:$("slateTitle").value || "Untitled Document", slate_content:$("slateContent").value || ""})
    });
    await loadVault();
    $("connectionNote").textContent = "ComfyUI workflow completed and saved to chat.";
  } catch (error) { $("comfyOutput").textContent = error.message; }
  finally { button.disabled = false; }
}

async function loadDiagnostics() {
  if (!authenticated) return;
  const panel = $("diagnosticsPanel");
  panel.hidden = false;
  panel.textContent = "Checking configured services...";
  try {
    const data = await api("/api/diagnostics");
    const rows = [
      ["Google Drive vault", data.vault.configured ? "Configured" : "Missing server settings"],
      ["AI chat · Gemma", data.chat_generation?.configured ? "Cloudflare Workers AI · " + data.chat_generation.model : (data.chat_generation?.detail || "Not configured")],
      ["Cloudflare FLUX", data.image_generation.configured ? "Configured" : "Not configured"],
      ["Hugging Face Wan 2.2", "Public Space · free daily quota applies"],
      ["ComfyUI", data.comfyui.configured ? "Configured" : "Not configured"],
      ["Signup email", data.smtp.configured ? "Configured" : "Not configured"]
    ];
    panel.replaceChildren();
    rows.forEach(([name, value]) => {
      const row = document.createElement("div");
      row.className = "diagnostic-row";
      const label = document.createElement("strong");
      label.textContent = name;
      const detail = document.createElement("span");
      detail.textContent = value;
      row.append(label, detail);
      panel.append(row);
    });
  } catch (error) { panel.textContent = error.message; }
}

async function initialize() {
  try {
    await api("/api/health");
    backendReady = true;
    $("connectionNote").textContent = "YN-12 API connected.";
    try {
      const user = await api("/api/me");
      authenticated = true;
      $("userName").textContent = user.name || "YN-12";
      $("userEmail").textContent = user.email || "";
      $("connectionNote").textContent = "Signed in · account and vault connected.";
      showAuth(false);
      await loadVault();
      await loadDiagnostics();
    } catch (error) {
      showAuth(true);
      $("connectionNote").textContent = error.message;
    }
  } catch {
    backendReady = false;
    $("connectionNote").textContent = "Website preview · secure API not connected yet.";
    renderHistory();
  }
}

let pendingLoginChallenge = "";

$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  $("authMessage").textContent = "Checking credentials and sending your email code...";
  const submit = $("loginForm").querySelector('button[type="submit"]');
  submit.disabled = true;
  try {
    const result = await api("/api/auth/login", {method:"POST", body:JSON.stringify({email:form.get("email"), password:form.get("password")})});
    pendingLoginChallenge = result.challenge_id;
    $("loginForm").hidden = true;
    $("signupForm").hidden = true;
    $("otpForm").hidden = false;
    $("authTabs").hidden = true;
    $("otpEmailHint").textContent = "We sent a 6-digit code to " + result.email_hint + ". It expires in 5 minutes.";
    $("authMessage").textContent = "Check your inbox for the verification code.";
    $("otpCode").focus();
  } catch (error) { $("authMessage").textContent = error.message; }
  finally { submit.disabled = false; }
});

$("otpForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const code = $("otpCode").value.trim();
  const submit = $("otpForm").querySelector('button[type="submit"]');
  submit.disabled = true;
  $("authMessage").textContent = "Verifying your code...";
  try {
    const user = await api("/api/auth/verify-otp", {method:"POST", body:JSON.stringify({challenge_id:pendingLoginChallenge, code})});
    pendingLoginChallenge = "";
    authenticated = true;
    $("userName").textContent = user.name || "YN-12";
    $("userEmail").textContent = user.email || "";
    $("otpForm").hidden = true;
    $("authTabs").hidden = false;
    $("otpCode").value = "";
    showAuth(false);
    await loadVault();
    await loadDiagnostics();
    $("connectionNote").textContent = "Email verified · signed in · account and vault connected.";
  } catch (error) { $("authMessage").textContent = error.message; }
  finally { submit.disabled = false; }
});

$("backToLogin").onclick = () => {
  pendingLoginChallenge = "";
  $("otpForm").hidden = true;
  $("otpCode").value = "";
  $("authTabs").hidden = false;
  setAuthTab("login");
};

$("signupForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  $("authMessage").textContent = "Creating your account...";
  try {
    const user = await api("/api/auth/signup", {method:"POST", body:JSON.stringify({name:form.get("name"), email:form.get("email"), password:form.get("password")})});
    authenticated = true;
    $("userName").textContent = user.name || "YN-12";
    $("userEmail").textContent = user.email || "";
    showAuth(false);
    $("connectionNote").textContent = user.welcome_email_sent ? "Account created · welcome email sent." : "Account created · welcome email could not be sent; check server SMTP settings.";
    await loadVault();
    await loadDiagnostics();
  } catch (error) { $("authMessage").textContent = error.message; }
});

document.querySelectorAll("[data-auth-tab]").forEach((button) => button.addEventListener("click", () => setAuthTab(button.dataset.authTab)));
const performLogout = async () => {
  const buttons = [$("logoutButton"), $("topbarLogoutButton")].filter(Boolean);
  buttons.forEach((button) => { button.disabled = true; });
  try {
    await api("/api/auth/logout", {method:"POST"});
    authenticated = false; conversations = []; current = []; currentChatId = "";
    renderHistory(); showAuth(true); setAuthTab("login");
  } catch (error) {
    $("connectionNote").textContent = "Could not log out: " + error.message;
  } finally {
    buttons.forEach((button) => { button.disabled = false; });
  }
};
$("logoutButton").onclick = performLogout;
$("topbarLogoutButton").onclick = performLogout;
$("memoryForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const fact = $("memoryInput").value.trim();
  if (!fact || !authenticated) return;
  try {
    await api("/api/memories", {method:"POST", body:JSON.stringify({fact})});
    $("memoryInput").value = "";
    await loadVault();
  } catch (error) { $("connectionNote").textContent = error.message; }
});

$("send").onclick = send;
$("newChat").onclick = newChat;
$("clearHistory").onclick = () => authenticated ? loadVault() : renderHistory();
promptBox.addEventListener("input", () => {
  promptBox.style.height = "auto";
  promptBox.style.height = Math.min(promptBox.scrollHeight, 180) + "px";
});
promptBox.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) { event.preventDefault(); send(); }
});
document.querySelectorAll("[data-mode]").forEach((button) => button.addEventListener("click", () => setMode(button.dataset.mode)));
document.querySelectorAll("[data-tool]").forEach((button) => button.addEventListener("click", () => {
  const tool = button.dataset.tool;
  if (tool === "files") { $("fileInput").click(); return; }
  setMode(tool);
}));
document.querySelectorAll("[data-prompt]").forEach((button) => button.addEventListener("click", () => { promptBox.value = button.dataset.prompt; promptBox.focus(); }));
$("fileInput").addEventListener("change", (event) => {
  attachedFiles = [...attachedFiles, ...event.target.files];
  $("fileNames")?.remove();
  if (!attachedFiles.length) return;
  const row = document.createElement("div");
  row.id = "fileNames";
  attachedFiles.forEach((file) => {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    chip.textContent = "📎 " + file.name;
    row.append(chip);
  });
  $("composer").insertBefore(row, promptBox);
});
$("runCode").onclick = runPython;
$("previewSite").onclick = previewWebsite;
$("downloadCode").onclick = () => downloadText(mode === "website" ? "yn12-website.html" : "yn12-program.py", $("codeEditor").value, mode === "website" ? "text/html" : "text/x-python");
$("clearCode").onclick = () => { $("codeEditor").value = ""; $("codeOutput").textContent = "Editor cleared."; saveWorkspace(); };
$("codeEditor").addEventListener("change", saveWorkspace);
$("saveSlate").onclick = saveSlate;
$("exportPdf").onclick = () => exportSlate("pdf");
$("exportDocx").onclick = () => exportSlate("docx");
$("exportGoogle").onclick = () => exportSlate("google");
$("runWorkflow").onclick = runComfyWorkflow;
$("diagnosticsButton").onclick = loadDiagnostics;

function closeMenu() {
  $("sidebar").classList.remove("open");
  $("scrim").classList.remove("show");
}
$("openSidebar").onclick = () => { $("sidebar").classList.add("open"); $("scrim").classList.add("show"); };
$("closeSidebar").onclick = closeMenu;
$("scrim").onclick = closeMenu;
renderHistory();
initialize();
