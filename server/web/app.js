const defaultCodexOptions = {
  mode: "exec",
  model: "",
  profile: "",
  profile_v2: "",
  sandbox: "workspace-write",
  approval: "never",
  search: false,
  oss: false,
  local_provider: "",
  color: "auto",
  images: "",
  add_dirs: "",
  config_overrides: "",
  enable_features: "",
  disable_features: "",
  output_schema: "",
  output_last_message: "",
  strict_config: false,
  dangerously_bypass_approvals_and_sandbox: false,
  dangerously_bypass_hook_trust: false,
  skip_git_repo_check: false,
  ephemeral: false,
  ignore_user_config: false,
  ignore_rules: false,
  session_id: "",
  resume_last: true,
  resume_all: false,
  review_uncommitted: true,
  review_base: "",
  review_commit: "",
  review_title: "",
  raw_args: "",
  custom_args: "",
};

const state = {
  token: localStorage.getItem("codexRemote.token") || "",
  project: localStorage.getItem("codexRemote.project") || "",
  tab: "files",
  path: "",
  taskId: localStorage.getItem("codexRemote.taskId") || "",
  taskTimer: 0,
  diffMode: localStorage.getItem("codexRemote.diffMode") || "side",
  codexOptions: loadCodexOptions(),
  chatMessages: [],
};

const el = {
  statusText: document.querySelector("#statusText"),
  settingsButton: document.querySelector("#settingsButton"),
  settingsPanel: document.querySelector("#settingsPanel"),
  tokenInput: document.querySelector("#tokenInput"),
  projectSelect: document.querySelector("#projectSelect"),
  saveSettingsButton: document.querySelector("#saveSettingsButton"),
  refreshProjectsButton: document.querySelector("#refreshProjectsButton"),
  filesTab: document.querySelector("#filesTab"),
  changesTab: document.querySelector("#changesTab"),
  codexTab: document.querySelector("#codexTab"),
  main: document.querySelector("#main"),
  toast: document.querySelector("#toast"),
};

el.tokenInput.value = state.token;

el.settingsButton.addEventListener("click", () => {
  el.settingsPanel.classList.toggle("open");
});
el.saveSettingsButton.addEventListener("click", saveSettings);
el.refreshProjectsButton.addEventListener("click", loadProjects);
el.filesTab.addEventListener("click", () => switchTab("files"));
el.changesTab.addEventListener("click", () => switchTab("changes"));
el.codexTab.addEventListener("click", () => switchTab("codex"));
el.projectSelect.addEventListener("change", () => {
  state.project = el.projectSelect.value;
  localStorage.setItem("codexRemote.project", state.project);
  state.chatMessages = loadChatHistory();
  render();
});

window.addEventListener("load", async () => {
  if ("serviceWorker" in navigator) {
    navigator.serviceWorker.register("/sw.js").catch(() => {});
  }
  if (!state.token) {
    el.settingsPanel.classList.add("open");
    setStatus("输入 Token 后连接");
    render();
    return;
  }
  await loadProjects();
  render();
});

function loadCodexOptions() {
  try {
    const saved = JSON.parse(localStorage.getItem("codexRemote.codexOptions") || "{}");
    return { ...defaultCodexOptions, ...saved };
  } catch {
    return { ...defaultCodexOptions };
  }
}

function saveCodexOptions(options) {
  state.codexOptions = { ...defaultCodexOptions, ...options };
  localStorage.setItem("codexRemote.codexOptions", JSON.stringify(state.codexOptions));
}

function chatStorageKey() {
  return `codexRemote.chat.${state.project || "default"}`;
}

function loadChatHistory() {
  try {
    const value = JSON.parse(localStorage.getItem(chatStorageKey()) || "[]");
    return Array.isArray(value) ? value : [];
  } catch {
    return [];
  }
}

function saveChatHistory(items = state.chatMessages) {
  const compact = items
    .filter((item) => item && item.role && typeof item.content === "string" && item.content.trim())
    .slice(-80);
  state.chatMessages = compact;
  localStorage.setItem(chatStorageKey(), JSON.stringify(compact));
}

function appendChatHistory(items) {
  const merged = [...state.chatMessages];
  for (const item of items || []) {
    if (!item || !item.role || !item.content) continue;
    const last = merged[merged.length - 1];
    if (last && last.role === item.role && last.content === item.content) continue;
    merged.push({ role: item.role, content: item.content, time: item.time || Date.now() });
  }
  saveChatHistory(merged);
}

function saveSettings() {
  state.token = el.tokenInput.value.trim();
  state.project = el.projectSelect.value || state.project;
  localStorage.setItem("codexRemote.token", state.token);
  localStorage.setItem("codexRemote.project", state.project);
  loadProjects().then(render);
}

async function loadProjects() {
  if (!state.token) {
    toast("请输入 Token");
    return;
  }
  setStatus("连接中...");
  try {
    const health = await api("/health");
    const data = await api("/projects");
    const projects = data.projects || [];
    el.projectSelect.innerHTML = "";
    for (const project of projects) {
      const option = document.createElement("option");
      option.value = project;
      option.textContent = project;
      el.projectSelect.append(option);
    }
    if (!projects.includes(state.project)) {
      state.project = projects[0] || "";
    }
    el.projectSelect.value = state.project;
    localStorage.setItem("codexRemote.project", state.project);
    setStatus(`${health.name || "已连接"} · ${state.project || "无项目"}`);
    el.settingsPanel.classList.toggle("open", !state.project);
  } catch (error) {
    setStatus(error.message);
    el.settingsPanel.classList.add("open");
  }
}

function switchTab(tab) {
  state.tab = tab;
  render();
}

function setStatus(message) {
  el.statusText.textContent = message;
}

function render() {
  el.filesTab.classList.toggle("active", state.tab === "files");
  el.changesTab.classList.toggle("active", state.tab === "changes");
  el.codexTab.classList.toggle("active", state.tab === "codex");
  window.clearTimeout(state.taskTimer);
  if (!state.token || !state.project) {
    el.main.innerHTML = `<div class="empty">打开连接设置，填写 Token 并选择项目。</div>`;
    return;
  }
  if (state.tab === "files") {
    renderFiles();
  } else if (state.tab === "changes") {
    renderChanges();
  } else {
    renderCodex();
  }
}

async function renderFiles() {
  el.main.innerHTML = `
    <div class="toolbar">
      <div class="pathText">${escapeHtml(state.path || "/")}</div>
      <button id="rootButton" class="secondaryButton" type="button">根目录</button>
      <button id="refreshButton" class="secondaryButton" type="button">刷新</button>
    </div>
    <div id="fileList" class="list"><div class="empty">正在读取目录...</div></div>
  `;
  document.querySelector("#rootButton").addEventListener("click", () => {
    state.path = "";
    renderFiles();
  });
  document.querySelector("#refreshButton").addEventListener("click", renderFiles);
  const list = document.querySelector("#fileList");

  try {
    const data = await api(`/projects/${enc(state.project)}/files?path=${enc(state.path)}`);
    state.path = data.path || "";
    const rows = [];
    if (data.parent !== null && data.parent !== undefined) {
      rows.push(fileRow({ name: "..", path: data.parent, directory: true }, "上级目录"));
    }
    for (const item of data.items || []) {
      rows.push(fileRow(item, item.directory ? "目录" : `${formatSize(item.size)} · ${formatDate(item.modified)}`));
    }
    list.innerHTML = "";
    if (!rows.length) {
      list.innerHTML = `<div class="empty">目录为空</div>`;
      return;
    }
    rows.forEach((row) => list.append(row));
  } catch (error) {
    list.innerHTML = `<div class="error">${escapeHtml(error.message)}</div>`;
  }
}

function fileRow(item, meta) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "row";
  button.innerHTML = `
    <span class="rowIcon ${item.directory ? "" : "file"}">${item.directory ? "/" : "&lt;&gt;"}</span>
    <span>
      <span class="rowTitle">${escapeHtml(item.name)}</span>
      <span class="rowMeta">${escapeHtml(meta || "")}</span>
    </span>
  `;
  button.addEventListener("click", () => {
    if (item.directory) {
      state.path = item.path || "";
      renderFiles();
    } else {
      renderEditor(item.path);
    }
  });
  return button;
}

async function renderEditor(path) {
  el.main.innerHTML = `
    <div class="toolbar">
      <button id="backButton" class="secondaryButton" type="button">返回</button>
      <div class="pathText">${escapeHtml(path)}</div>
      <button id="saveButton" class="primaryButton" type="button" disabled>保存</button>
    </div>
    <div class="editor"><textarea id="editorText" spellcheck="false">正在读取文件...</textarea></div>
  `;
  document.querySelector("#backButton").addEventListener("click", renderFiles);
  const saveButton = document.querySelector("#saveButton");
  const editorText = document.querySelector("#editorText");

  try {
    const data = await api(`/projects/${enc(state.project)}/file?path=${enc(path)}`);
    editorText.value = data.content || "";
    saveButton.disabled = !data.editable;
    saveButton.addEventListener("click", async () => {
      saveButton.disabled = true;
      try {
        await api(`/projects/${enc(state.project)}/file`, {
          method: "POST",
          body: JSON.stringify({ path, content: editorText.value }),
        });
        toast("已保存");
      } catch (error) {
        toast(error.message);
      } finally {
        saveButton.disabled = false;
      }
    });
  } catch (error) {
    editorText.value = error.message;
  }
}

async function renderChanges() {
  el.main.innerHTML = `
    <div class="toolbar">
      <div class="pathText">修改记录</div>
      <button id="refreshButton" class="secondaryButton" type="button">刷新</button>
    </div>
    <div id="changesList" class="list"><div class="empty">正在读取 git 状态...</div></div>
  `;
  document.querySelector("#refreshButton").addEventListener("click", renderChanges);
  const list = document.querySelector("#changesList");

  try {
    const data = await api(`/projects/${enc(state.project)}/changes`);
    list.innerHTML = "";
    const summary = document.createElement("div");
    summary.className = "empty";
    summary.textContent = `${data.branch ? `分支 ${data.branch}\n` : ""}${data.summary || ""}`;
    list.append(summary);
    for (const item of data.files || []) {
      list.append(changeRow(item));
    }
  } catch (error) {
    list.innerHTML = `<div class="error">${escapeHtml(error.message)}</div>`;
  }
}

function changeRow(item) {
  const button = document.createElement("button");
  button.type = "button";
  button.className = "row changeRow";
  const rename = item.old_path ? `${item.old_path} -> ${item.path}` : item.path;
  button.innerHTML = `
    <span>
      <span class="rowTitle">${escapeHtml(rename)}</span>
      <span class="rowMeta">点击查看左右对比</span>
    </span>
    <span class="badge">${escapeHtml(item.status)}</span>
  `;
  button.addEventListener("click", () => renderDiff(item.path));
  return button;
}

async function renderDiff(path) {
  el.main.innerHTML = `
    <div class="toolbar">
      <button id="backButton" class="secondaryButton" type="button">返回</button>
      <div class="pathText">${escapeHtml(path)}</div>
      <button id="viewButton" class="secondaryButton" type="button">${state.diffMode === "side" ? "单栏" : "双栏"}</button>
    </div>
    <div id="diffMount" class="diffMount"><div class="empty">正在读取对比...</div></div>
  `;
  document.querySelector("#backButton").addEventListener("click", renderChanges);
  document.querySelector("#viewButton").addEventListener("click", () => {
    state.diffMode = state.diffMode === "side" ? "unified" : "side";
    localStorage.setItem("codexRemote.diffMode", state.diffMode);
    renderDiff(path);
  });
  const mount = document.querySelector("#diffMount");
  try {
    const data = await api(`/projects/${enc(state.project)}/diff-view?path=${enc(path)}`);
    mount.innerHTML = "";
    mount.append(renderDiffView(data));
  } catch (error) {
    mount.innerHTML = `<div class="error">${escapeHtml(error.message)}</div>`;
  }
}

function renderDiffView(data) {
  if (data.binary) {
    const box = document.createElement("div");
    box.className = "empty";
    box.textContent = data.message || "二进制文件无法对比";
    return box;
  }
  if (state.diffMode === "unified") {
    return renderUnifiedDiff(data);
  }
  return renderSideDiff(data);
}

function renderSideDiff(data) {
  const wrap = document.createElement("div");
  wrap.className = "diffScroller";
  wrap.innerHTML = `
    <div class="diffHeaderGrid">
      <div>${escapeHtml(data.old_path || data.path)} · ${escapeHtml(data.old_label || "旧版")}</div>
      <div>${escapeHtml(data.path)} · ${escapeHtml(data.new_label || "新版")}</div>
    </div>
  `;
  for (const hunk of data.hunks || []) {
    const h = document.createElement("div");
    h.className = "diffHunkHeader";
    h.textContent = hunk.header || "";
    wrap.append(h);
    for (const row of hunk.rows || []) {
      const line = document.createElement("div");
      line.className = `diffRow ${row.kind || "equal"}`;
      line.innerHTML = `
        <div class="lineNo">${escapeHtml(row.old_no)}</div>
        <pre>${escapeHtml(row.old)}</pre>
        <div class="lineNo">${escapeHtml(row.new_no)}</div>
        <pre>${escapeHtml(row.new)}</pre>
      `;
      wrap.append(line);
    }
  }
  if (!data.hunks || data.hunks.length === 0) {
    wrap.append(emptyNode("没有对比内容"));
  }
  return wrap;
}

function renderUnifiedDiff(data) {
  const wrap = document.createElement("div");
  wrap.className = "unifiedDiff";
  for (const hunk of data.hunks || []) {
    const h = document.createElement("div");
    h.className = "diffHunkHeader";
    h.textContent = hunk.header || "";
    wrap.append(h);
    for (const row of hunk.rows || []) {
      if (row.kind === "equal") {
        wrap.append(unifiedLine("equal", " ", row.new_no, row.new));
      } else if (row.kind === "delete") {
        wrap.append(unifiedLine("delete", "-", row.old_no, row.old));
      } else if (row.kind === "insert") {
        wrap.append(unifiedLine("insert", "+", row.new_no, row.new));
      } else {
        if (row.old !== "") wrap.append(unifiedLine("delete", "-", row.old_no, row.old));
        if (row.new !== "") wrap.append(unifiedLine("insert", "+", row.new_no, row.new));
      }
    }
  }
  if (!data.hunks || data.hunks.length === 0) {
    wrap.append(emptyNode("没有对比内容"));
  }
  return wrap;
}

function unifiedLine(kind, marker, number, text) {
  const line = document.createElement("div");
  line.className = `unifiedLine ${kind}`;
  line.innerHTML = `
    <span class="lineNo">${escapeHtml(number)}</span>
    <span class="diffMark">${marker}</span>
    <pre>${escapeHtml(text)}</pre>
  `;
  return line;
}

function emptyNode(message) {
  const node = document.createElement("div");
  node.className = "empty";
  node.textContent = message;
  return node;
}

function renderCodex() {
  const options = state.codexOptions;
  state.chatMessages = loadChatHistory();
  el.main.innerHTML = `
    <div class="chatShell">
      <div class="chatTop">
        <label class="field compactField">
          <span>模式</span>
          <select id="codexMode" data-codex-option="mode">
            ${optionHtml("exec", "执行任务", options.mode)}
            ${optionHtml("resume", "继续会话", options.mode)}
            ${optionHtml("review", "代码审查", options.mode)}
            ${optionHtml("custom", "自定义参数", options.mode)}
          </select>
        </label>
        <button id="newChatButton" class="secondaryButton" type="button">新对话</button>
      </div>
      <details class="advancedBox">
        <summary>运行参数</summary>
        <div id="modeFields" class="optionGrid"></div>
        <div id="advancedFields" class="optionGrid optionGap"></div>
      </details>
      <details class="advancedBox">
        <summary>高级开关</summary>
        <div id="flagFields" class="checkGrid"></div>
      </details>
      <div id="chatMessages" class="chatMessages"></div>
      <details class="debugBox">
        <summary>调试记录</summary>
        <pre id="taskOutput" class="debugOutput">${state.taskId ? "正在读取任务..." : "还没有任务"}</pre>
      </details>
      <form id="chatComposer" class="chatComposer">
        <textarea id="promptText" class="chatInput" rows="1" placeholder="发消息给 Codex"></textarea>
        <button id="startButton" class="sendButton" type="submit" aria-label="发送">↑</button>
        <button id="cancelButton" class="stopButton" type="button" aria-label="停止" hidden>■</button>
      </form>
    </div>
  `;

  const modeSelect = document.querySelector("#codexMode");
  const modeFields = document.querySelector("#modeFields");
  const advancedFields = document.querySelector("#advancedFields");
  const flagFields = document.querySelector("#flagFields");
  const promptText = document.querySelector("#promptText");
  const composer = document.querySelector("#chatComposer");
  const startButton = document.querySelector("#startButton");
  const cancelButton = document.querySelector("#cancelButton");
  const output = document.querySelector("#taskOutput");
  const messages = document.querySelector("#chatMessages");
  const newChatButton = document.querySelector("#newChatButton");

  const rerenderOptions = () => {
    const latest = collectCodexOptions();
    saveCodexOptions(latest);
    renderCodexOptionFields(latest, modeFields, advancedFields, flagFields);
    bindCodexOptionPersistence();
  };

  modeSelect.addEventListener("change", rerenderOptions);
  renderCodexOptionFields(options, modeFields, advancedFields, flagFields);
  bindCodexOptionPersistence();
  renderStoredChat(messages);
  newChatButton.addEventListener("click", () => {
    window.clearTimeout(state.taskTimer);
    state.taskId = "";
    localStorage.removeItem("codexRemote.taskId");
    state.chatMessages = [];
    saveChatHistory([]);
    output.textContent = "还没有任务";
    setTaskControls(false, startButton, cancelButton);
    renderChatPlaceholder(messages);
  });
  promptText.addEventListener("input", () => autoGrow(promptText));
  promptText.addEventListener("keydown", (event) => {
    if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
      event.preventDefault();
      composer.requestSubmit();
    }
  });

  composer.addEventListener("submit", async (event) => {
    event.preventDefault();
    const prompt = promptText.value.trim();
    const latest = collectCodexOptions();
    saveCodexOptions(latest);
    if (!prompt && !["review", "custom"].includes(latest.mode)) {
      toast("请输入任务");
      return;
    }
    startButton.disabled = true;
    setTaskControls(true, startButton, cancelButton);
    promptText.value = "";
    autoGrow(promptText);
    if (prompt) {
      appendChatHistory([{ role: "user", content: prompt, time: Date.now() }]);
    }
    renderChatMessages(
      {
        status: "queued",
        messages: state.chatMessages,
        activity: [{ kind: "queued", text: "正在启动 Codex..." }],
        output: "正在启动 Codex...",
      },
      messages,
      output
    );
    try {
      const task = await api(`/projects/${enc(state.project)}/codex/tasks`, {
        method: "POST",
        body: JSON.stringify({ prompt, options: latest }),
      });
      state.taskId = task.id;
      localStorage.setItem("codexRemote.taskId", state.taskId);
      renderTask(task, messages, output);
      scheduleTaskRefresh(messages, output);
    } catch (error) {
      renderChatMessages(
        {
          status: "failed",
          messages: prompt ? [{ role: "user", content: prompt }] : [],
          activity: [{ kind: "error", text: error.message }],
          output: error.message,
        },
        messages,
        output
      );
    } finally {
      startButton.disabled = false;
    }
  });
  cancelButton.addEventListener("click", () => cancelTask(messages, output, startButton, cancelButton));
  if (state.taskId) {
    refreshTask(messages, output, startButton, cancelButton);
  }
}

function renderCodexOptionFields(options, modeFields, advancedFields, flagFields) {
  modeFields.innerHTML = modeFieldsHtml(options);
  advancedFields.innerHTML = advancedFieldsHtml(options);
  flagFields.innerHTML = flagFieldsHtml(options);
  for (const input of [modeFields, advancedFields, flagFields].flatMap((node) =>
    Array.from(node.querySelectorAll("[data-codex-option]"))
  )) {
    const value = options[input.dataset.codexOption];
    if (input.type === "checkbox") {
      input.checked = Boolean(value);
    } else {
      input.value = value || "";
    }
  }
}

function modeFieldsHtml(options) {
  if (options.mode === "resume") {
    return `
      ${checkboxField("resume_last", "继续最近会话", options.resume_last)}
      ${checkboxField("resume_all", "查找所有会话", options.resume_all)}
      ${textField("session_id", "会话 ID", options.session_id, "为空时配合最近会话")}
    `;
  }
  if (options.mode === "review") {
    return `
      ${checkboxField("review_uncommitted", "审查未提交修改", options.review_uncommitted)}
      ${textField("review_base", "Base 分支", options.review_base, "例如 main")}
      ${textField("review_commit", "指定 Commit", options.review_commit, "commit sha")}
      ${textField("review_title", "审查标题", options.review_title, "可选")}
    `;
  }
  if (options.mode === "custom") {
    return `
      ${textareaField("custom_args", "自定义 Codex 参数", options.custom_args, "例如：exec --json --cd . --sandbox workspace-write")}
    `;
  }
  return `
    ${selectField("sandbox", "沙箱", options.sandbox, [
      ["workspace-write", "workspace-write"],
      ["read-only", "read-only"],
      ["danger-full-access", "danger-full-access"],
    ])}
    ${selectField("approval", "审批策略", options.approval, [
      ["never", "never"],
      ["on-request", "on-request"],
      ["untrusted", "untrusted"],
      ["on-failure", "on-failure"],
    ])}
    ${checkboxField("search", "启用联网搜索", options.search)}
    ${textareaField("add_dirs", "额外可写目录", options.add_dirs, "每行一个项目内路径")}
  `;
}

function advancedFieldsHtml(options) {
  if (options.mode === "custom") {
    return `
      ${textareaField("raw_args", "追加参数", options.raw_args, "可选")}
    `;
  }
  return `
    ${textField("model", "模型", options.model, "默认使用 Codex 配置")}
    ${textField("profile", "Profile", options.profile, "config.toml profile")}
    ${textField("profile_v2", "Profile v2", options.profile_v2, "$CODEX_HOME/<name>.config.toml")}
    ${textareaField("images", "图片路径", options.images, "每行一个项目内图片路径")}
    ${textareaField("config_overrides", "配置覆盖", options.config_overrides, "每行一个 key=value")}
    ${textareaField("enable_features", "启用 feature", options.enable_features, "每行一个 feature")}
    ${textareaField("disable_features", "禁用 feature", options.disable_features, "每行一个 feature")}
    ${textField("output_schema", "输出 JSON Schema", options.output_schema, "项目内 schema 文件")}
    ${textField("output_last_message", "最后消息输出文件", options.output_last_message, "项目内路径")}
    ${selectField("color", "颜色输出", options.color, [
      ["auto", "auto"],
      ["never", "never"],
      ["always", "always"],
    ])}
    ${checkboxField("oss", "使用本地 OSS Provider", options.oss)}
    ${selectField("local_provider", "本地 Provider", options.local_provider, [
      ["", "默认"],
      ["ollama", "ollama"],
      ["lmstudio", "lmstudio"],
    ])}
    ${textareaField("raw_args", "追加 exec 参数", options.raw_args, "用于当前 CLI 新增但页面未列出的参数")}
  `;
}

function flagFieldsHtml(options) {
  return `
    ${checkboxField("strict_config", "严格配置检查", options.strict_config)}
    ${checkboxField("skip_git_repo_check", "允许非 Git 目录", options.skip_git_repo_check)}
    ${checkboxField("ephemeral", "不保存会话文件", options.ephemeral)}
    ${checkboxField("ignore_user_config", "忽略用户配置", options.ignore_user_config)}
    ${checkboxField("ignore_rules", "忽略 rules", options.ignore_rules)}
    ${checkboxField("dangerously_bypass_approvals_and_sandbox", "跳过审批和沙箱", options.dangerously_bypass_approvals_and_sandbox)}
    ${checkboxField("dangerously_bypass_hook_trust", "跳过 hook trust", options.dangerously_bypass_hook_trust)}
  `;
}

function bindCodexOptionPersistence() {
  document.querySelectorAll("[data-codex-option]").forEach((input) => {
    input.addEventListener("change", () => saveCodexOptions(collectCodexOptions()));
    input.addEventListener("input", () => saveCodexOptions(collectCodexOptions()));
  });
}

function collectCodexOptions() {
  const options = { ...state.codexOptions };
  document.querySelectorAll("[data-codex-option]").forEach((input) => {
    const key = input.dataset.codexOption;
    options[key] = input.type === "checkbox" ? input.checked : input.value;
  });
  return { ...defaultCodexOptions, ...options };
}

function textField(name, label, value, placeholder = "") {
  return `
    <label class="field">
      <span>${escapeHtml(label)}</span>
      <input data-codex-option="${name}" type="text" value="${escapeHtml(value || "")}" placeholder="${escapeHtml(placeholder)}">
    </label>
  `;
}

function textareaField(name, label, value, placeholder = "") {
  return `
    <label class="field wideField">
      <span>${escapeHtml(label)}</span>
      <textarea data-codex-option="${name}" rows="3" placeholder="${escapeHtml(placeholder)}">${escapeHtml(value || "")}</textarea>
    </label>
  `;
}

function checkboxField(name, label, checked) {
  return `
    <label class="checkField">
      <input data-codex-option="${name}" type="checkbox" ${checked ? "checked" : ""}>
      <span>${escapeHtml(label)}</span>
    </label>
  `;
}

function selectField(name, label, value, options) {
  return `
    <label class="field">
      <span>${escapeHtml(label)}</span>
      <select data-codex-option="${name}">
        ${options.map(([itemValue, text]) => optionHtml(itemValue, text, value)).join("")}
      </select>
    </label>
  `;
}

function optionHtml(value, label, current) {
  return `<option value="${escapeHtml(value)}" ${value === current ? "selected" : ""}>${escapeHtml(label)}</option>`;
}

async function refreshTask(messages, output, startButton = null, cancelButton = null) {
  if (!state.taskId) return;
  try {
    const task = await api(`/projects/${enc(state.project)}/codex/tasks/${enc(state.taskId)}`);
    renderTask(task, messages, output);
    if (task.status === "running" || task.status === "queued") {
      setTaskControls(true, startButton, cancelButton);
      scheduleTaskRefresh(messages, output, startButton, cancelButton);
    } else {
      setTaskControls(false, startButton, cancelButton);
    }
  } catch (error) {
    output.textContent = error.message;
    setTaskControls(false, startButton, cancelButton);
  }
}

function scheduleTaskRefresh(messages, output, startButton = null, cancelButton = null) {
  window.clearTimeout(state.taskTimer);
  state.taskTimer = window.setTimeout(() => {
    if (state.tab === "codex") {
      refreshTask(messages, output, startButton, cancelButton);
    }
  }, 2200);
}

async function cancelTask(messages, output, startButton, cancelButton) {
  if (!state.taskId) return;
  cancelButton.disabled = true;
  try {
    const task = await api(`/projects/${enc(state.project)}/codex/tasks/${enc(state.taskId)}/cancel`, {
      method: "POST",
      body: "{}",
    });
    window.clearTimeout(state.taskTimer);
    renderTask(task, messages, output);
    setTaskControls(false, startButton, cancelButton);
  } catch (error) {
    toast(error.message);
    cancelButton.disabled = false;
  }
}

function setTaskControls(running, startButton, cancelButton) {
  if (!startButton || !cancelButton) return;
  startButton.hidden = running;
  startButton.disabled = running;
  cancelButton.hidden = !running;
  cancelButton.disabled = false;
}

function renderTask(task, messages, output) {
  renderChatMessages(task, messages, output);
}

function renderChatPlaceholder(messages) {
  messages.innerHTML = `
    <div class="chatEmpty">
      <div class="assistantAvatar">C</div>
      <div>
        <strong>Codex Remote</strong>
        <p>选择项目后直接发任务。需要更细控制时展开运行参数。</p>
      </div>
    </div>
  `;
}

function renderStoredChat(messages) {
  if (!state.chatMessages.length) {
    renderChatPlaceholder(messages);
    return;
  }
  messages.innerHTML = "";
  for (const item of state.chatMessages) {
    messages.append(chatBubble(item));
  }
  messages.scrollTop = messages.scrollHeight;
}

function renderChatMessages(task, messages, output) {
  const exitText = task.exit_code === null || task.exit_code === undefined ? "" : ` exit=${task.exit_code}`;
  output.textContent = `任务 ${task.id || "new"}\n状态 ${task.status || "queued"}${exitText}\n\n${task.output || ""}`;
  output.scrollTop = output.scrollHeight;
  appendChatHistory(Array.isArray(task.messages) ? task.messages : []);
  const items = state.chatMessages;
  messages.innerHTML = "";
  if (!items.length) {
    renderChatPlaceholder(messages);
  } else {
    for (const item of items) {
      messages.append(chatBubble(item));
    }
  }
  const isLive = task.status === "running" || task.status === "queued";
  if (isLive) {
    messages.append(typingBubble(task.activity || []));
  } else if (task.status === "cancelled") {
    messages.append(systemBubble("任务已取消。"));
  } else if (task.status === "failed") {
    messages.append(systemBubble("任务失败，展开调试记录查看原因。"));
  }
  messages.scrollTop = messages.scrollHeight;
}

function chatBubble(message) {
  const role = message.role === "user" ? "user" : "assistant";
  const row = document.createElement("div");
  row.className = `chatRow ${role}`;
  const avatar = role === "assistant" ? `<div class="assistantAvatar">C</div>` : "";
  row.innerHTML = `
    ${avatar}
    <div class="bubble ${role}">${formatMessage(message.content || "")}</div>
  `;
  return row;
}

function typingBubble(activity) {
  const row = document.createElement("div");
  row.className = "chatRow assistant";
  const latest = Array.isArray(activity) && activity.length ? activity[activity.length - 1].text : "Codex 正在思考";
  row.innerHTML = `
    <div class="assistantAvatar">C</div>
    <div class="bubble assistant thinking">
      <span class="typingDots"><i></i><i></i><i></i></span>
      <span>${escapeHtml(latest || "Codex 正在思考")}</span>
    </div>
  `;
  return row;
}

function systemBubble(text) {
  const row = document.createElement("div");
  row.className = "systemBubble";
  row.textContent = text;
  return row;
}

function formatMessage(text) {
  const escaped = escapeHtml(text);
  return escaped
    .replace(/```([\s\S]*?)```/g, (_match, code) => `<pre class="messageCode">${code.trim()}</pre>`)
    .replace(/`([^`]+)`/g, "<code>$1</code>")
    .replace(/\n/g, "<br>");
}

function autoGrow(textarea) {
  textarea.style.height = "auto";
  textarea.style.height = `${Math.min(textarea.scrollHeight, 180)}px`;
}

async function api(path, options = {}) {
  const response = await fetch(path, {
    ...options,
    headers: {
      Authorization: `Bearer ${state.token}`,
      Accept: "application/json",
      "Content-Type": "application/json",
      ...(options.headers || {}),
    },
  });
  const text = await response.text();
  let data = {};
  if (text) {
    try {
      data = JSON.parse(text);
    } catch {
      data = { error: text };
    }
  }
  if (!response.ok) {
    throw new Error(data.error || `HTTP ${response.status}`);
  }
  return data;
}

function enc(value) {
  return encodeURIComponent(value || "");
}

function escapeHtml(value) {
  return String(value ?? "")
    .replaceAll("&", "&amp;")
    .replaceAll("<", "&lt;")
    .replaceAll(">", "&gt;")
    .replaceAll('"', "&quot;");
}

function formatSize(size) {
  if (size < 1024) return `${size} B`;
  if (size < 1024 * 1024) return `${(size / 1024).toFixed(1)} KB`;
  return `${(size / 1024 / 1024).toFixed(1)} MB`;
}

function formatDate(ms) {
  if (!ms) return "";
  return new Date(ms).toLocaleString([], {
    month: "2-digit",
    day: "2-digit",
    hour: "2-digit",
    minute: "2-digit",
  });
}

let toastTimer = 0;
function toast(message) {
  window.clearTimeout(toastTimer);
  el.toast.textContent = message;
  el.toast.classList.add("show");
  toastTimer = window.setTimeout(() => el.toast.classList.remove("show"), 2200);
}
