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

function setMode(next) {
  mode = next;
  document.querySelectorAll("[data-mode]").forEach((button) => button.classList.toggle("selected", button.dataset.mode === mode));
  document.querySelectorAll("[data-tool]").forEach((button) => button.classList.toggle("active", button.dataset.tool === mode));
  promptBox.placeholder = mode === "image" ? "Describe the image you want to create..." : mode === "video" ? "Describe the video you want to create..." : "Message YN-12...";
}

function addMedia(body, media, type) {
  (media || []).forEach((item) => {
    if (!item.b64) return;
    const element = document.createElement(type === "image" ? "img" : "video");
    element.className = "chat-attachment";
    element.controls = type === "video";
    element.alt = item.caption || item.filename || "Chat attachment";
    element.src = "data:" + (type === "image" ? "image/jpeg" : "video/mp4") + ";base64," + item.b64;
    body.append(element);
  });
}

function addMessage(role, text, media = {}) {
  const item = document.createElement("div");
  item.className = "message " + role;
  const avatar = document.createElement("div");
  avatar.className = "message-avatar";
  avatar.textContent = role === "user" ? "Y" : "Y";
  const body = document.createElement("div");
  body.className = "message-content";
  body.textContent = text || "";
  addMedia(body, media.images, "image");
  addMedia(body, media.videos, "video");
  item.append(avatar, body);
  messages.append(item);
  return body;
}

function showAuth(show) {
  $("authGate").hidden = !show;
}

function setAuthTab(tab) {
  document.querySelectorAll("[data-auth-tab]").forEach((button) => button.classList.toggle("selected", button.dataset.authTab === tab));
  $("loginForm").hidden = tab !== "login";
  $("signupForm").hidden = tab !== "signup";
  $("authMessage").textContent = "";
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
  conversations.slice().reverse().forEach((chat) => {
    const row = document.createElement("div");
    row.className = "history-row";
    const open = document.createElement("button");
    open.className = "history-entry";
    open.textContent = chat.title || "Chat";
    open.onclick = () => loadChat(chat.id);
    const remove = document.createElement("button");
    remove.className = "history-delete";
    remove.textContent = "×";
    remove.title = "Delete chat";
    remove.setAttribute("aria-label", "Delete chat");
    remove.onclick = async () => {
      if (!backendReady || !authenticated) return;
      try {
        await api("/api/chats/" + encodeURIComponent(chat.id), { method: "DELETE" });
        await loadVault();
        if (currentChatId === chat.id) newChat();
      } catch (error) {
        $("connectionNote").textContent = error.message;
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
      } catch (error) {
        $("connectionNote").textContent = error.message;
      }
    };
    row.append(text, remove);
    memoryRoot.append(row);
  });
}

async function loadChat(id) {
  try {
    const chat = await api("/api/chats/" + encodeURIComponent(id));
    currentChatId = id;
    current = (chat.messages || []).map((message) => ({
      role: message.role,
      text: message.content || "",
      images: message.images || [],
      videos: message.videos || []
    }));
    messages.replaceChildren();
    welcome.hidden = true;
    current.forEach((message) => addMessage(message.role, message.text, message));
    closeMenu();
  } catch (error) {
    $("connectionNote").textContent = error.message;
  }
}

function newChat() {
  current = [];
  currentChatId = "";
  messages.replaceChildren();
  welcome.hidden = false;
  promptBox.value = "";
  attachedFiles = [];
  $("fileInput").value = "";
  $("fileNames")?.remove();
  setMode("chat");
  promptBox.focus();
}

async function send() {
  const text = promptBox.value.trim();
  if (!text && !attachedFiles.length) return;
  const shown = text || "Please review the attached file.";
  welcome.hidden = true;
  current.push({ role: "user", text: shown });
  addMessage("user", shown);
  const files = attachedFiles.slice();
  files.forEach((file) => {
    const chip = document.createElement("span");
    chip.className = "file-chip";
    chip.textContent = "📎 " + file.name;
    messages.lastChild.querySelector(".message-content").append(chip);
  });
  promptBox.value = "";
  promptBox.style.height = "auto";
  attachedFiles = [];

  const notice = !backendReady
    ? "The website preview is running, but its backend is not connected yet. Your Streamlit app is unchanged."
    : !authenticated
      ? "Please sign in before using YN-12."
      : "The account and vault services are connected. Chat, file processing and media-generation endpoints are still being built.";
  current.push({ role: "assistant", text: notice });
  addMessage("assistant", notice);
}

async function initialize() {
  try {
    await api("/api/health");
    backendReady = true;
    $("connectionNote").textContent = "YN-12 secure API detected.";
    try {
      const user = await api("/api/me");
      authenticated = true;
      $("userName").textContent = user.name || "YN-12";
      $("userEmail").textContent = user.email || "";
      $("connectionNote").textContent = "Signed in · YN-12 account and vault connected.";
      showAuth(false);
      await loadVault();
    } catch (error) {
      if (error.message.includes("sign in") || error.message.includes("session")) {
        showAuth(true);
      } else {
        $("connectionNote").textContent = error.message;
        showAuth(true);
      }
    }
  } catch {
    backendReady = false;
    $("connectionNote").textContent = "Website preview · secure API not connected yet.";
    renderHistory();
  }
}

$("loginForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  $("authMessage").textContent = "Signing in...";
  try {
    const user = await api("/api/auth/login", {
      method: "POST",
      body: JSON.stringify({ email: form.get("email"), password: form.get("password") })
    });
    authenticated = true;
    $("userName").textContent = user.name || "YN-12";
    $("userEmail").textContent = user.email || "";
    showAuth(false);
    $("connectionNote").textContent = "Signed in · YN-12 account and vault connected.";
    await loadVault();
  } catch (error) {
    $("authMessage").textContent = error.message;
  }
});

$("signupForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const form = new FormData(event.currentTarget);
  $("authMessage").textContent = "Creating your account...";
  try {
    const user = await api("/api/auth/signup", {
      method: "POST",
      body: JSON.stringify({ name: form.get("name"), email: form.get("email"), password: form.get("password") })
    });
    authenticated = true;
    $("userName").textContent = user.name || "YN-12";
    $("userEmail").textContent = user.email || "";
    showAuth(false);
    $("connectionNote").textContent = user.welcome_email_sent ? "Account created · welcome email sent." : "Account created · welcome email could not be sent; SMTP may need configuration.";
    await loadVault();
  } catch (error) {
    $("authMessage").textContent = error.message;
  }
});

document.querySelectorAll("[data-auth-tab]").forEach((button) => button.addEventListener("click", () => setAuthTab(button.dataset.authTab)));
$("logoutButton").onclick = async () => {
  try { await api("/api/auth/logout", { method: "POST" }); } catch {}
  authenticated = false;
  conversations = [];
  renderHistory();
  showAuth(true);
  setAuthTab("login");
};
$("memoryForm").addEventListener("submit", async (event) => {
  event.preventDefault();
  const fact = $("memoryInput").value.trim();
  if (!fact || !backendReady || !authenticated) return;
  try {
    await api("/api/memories", { method: "POST", body: JSON.stringify({ fact }) });
    $("memoryInput").value = "";
    await loadVault();
  } catch (error) {
    $("connectionNote").textContent = error.message;
  }
});

$("send").onclick = send;
$("newChat").onclick = newChat;
$("clearHistory").onclick = () => authenticated ? loadVault() : renderHistory();
promptBox.addEventListener("input", () => {
  promptBox.style.height = "auto";
  promptBox.style.height = Math.min(promptBox.scrollHeight, 180) + "px";
});
promptBox.addEventListener("keydown", (event) => {
  if (event.key === "Enter" && !event.shiftKey) {
    event.preventDefault();
    send();
  }
});
document.querySelectorAll("[data-mode]").forEach((button) => button.addEventListener("click", () => setMode(button.dataset.mode)));
document.querySelectorAll("[data-tool]").forEach((button) => button.addEventListener("click", () => {
  setMode(button.dataset.tool);
  if (button.dataset.tool === "files") $("fileInput").click();
}));
document.querySelectorAll("[data-prompt]").forEach((button) => button.addEventListener("click", () => {
  promptBox.value = button.dataset.prompt;
  promptBox.focus();
}));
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

function closeMenu() {
  $("sidebar").classList.remove("open");
  $("scrim").classList.remove("show");
}
$("openSidebar").onclick = () => {
  $("sidebar").classList.add("open");
  $("scrim").classList.add("show");
};
$("closeSidebar").onclick = closeMenu;
$("scrim").onclick = closeMenu;
renderHistory();
initialize();
