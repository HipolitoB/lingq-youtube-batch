const PREFS_KEY = "lingq_yt_txt_prefs_v1";
const queue = [];

function loadPrefs() {
  const saved = JSON.parse(localStorage.getItem(PREFS_KEY) || "{}");
  if (saved.language) document.getElementById("lang-select").value = saved.language;
  if (saved.collection_id) document.getElementById("collection-id").value = saved.collection_id;
  if (saved.chunk_size) {
    document.getElementById("chunk-size").value = saved.chunk_size;
    document.getElementById("chunk-label").textContent = saved.chunk_size;
  }
}

function savePrefs() {
  localStorage.setItem(PREFS_KEY, JSON.stringify({
    language: document.getElementById("lang-select").value,
    collection_id: document.getElementById("collection-id").value,
    chunk_size: document.getElementById("chunk-size").value,
  }));
}

function renderQueue() {
  const tbody = document.getElementById("queue-body");
  tbody.innerHTML = queue.map((item, idx) => `
    <tr>
      <td>${item.title}</td>
      <td>${item.language}</td>
      <td>${item.text.length}</td>
      <td>${item.status}${item.detail ? ` (${item.detail})` : ""}</td>
      <td>${item.status === "error" ? `<button class="btn btn-secondary" onclick="retryItem(${idx})">Retry</button>` : ""}</td>
    </tr>
  `).join("");
  const done = queue.filter((q) => q.status === "done").length;
  const pct = queue.length ? Math.round((done / queue.length) * 100) : 0;
  document.getElementById("progress-fill").style.width = `${pct}%`;
}

async function addItem(title, text) {
  const language = document.getElementById("lang-select").value;
  queue.push({ title, text, language, status: "queued", detail: "" });
  renderQueue();
}

async function processItem(item) {
  item.status = "uploading";
  item.detail = "";
  renderQueue();
  try {
    const resp = await fetch("/api/import-txt", {
      method: "POST",
      headers: { "Content-Type": "application/json" },
      body: JSON.stringify({
        title: item.title,
        text: item.text,
        language: item.language,
        collection_id: document.getElementById("collection-id").value || null,
        chunk_size: Number(document.getElementById("chunk-size").value),
        strip_timestamps: document.getElementById("strip-timestamps").checked,
        dry_run: document.getElementById("dry-run").checked,
      }),
    });
    const data = await resp.json();
    if (!resp.ok) throw new Error(data.error || `HTTP ${resp.status}`);
    item.status = "done";
    item.detail = data.status === "dry_run" ? `${data.parts.length} part(s) preview` : "uploaded";
  } catch (err) {
    item.status = "error";
    item.detail = err.message;
  }
  renderQueue();
}

window.retryItem = async (idx) => {
  await processItem(queue[idx]);
};

document.getElementById("chunk-size").addEventListener("input", (e) => {
  document.getElementById("chunk-label").textContent = e.target.value;
  savePrefs();
});
document.getElementById("lang-select").addEventListener("change", savePrefs);
document.getElementById("collection-id").addEventListener("change", savePrefs);

document.getElementById("file-input").addEventListener("change", async (e) => {
  for (const file of e.target.files) {
    await addItem(file.name.replace(/\.txt$/i, ""), await file.text());
  }
});

const dz = document.getElementById("dropzone");
dz.addEventListener("dragover", (e) => e.preventDefault());
dz.addEventListener("drop", async (e) => {
  e.preventDefault();
  for (const file of e.dataTransfer.files) {
    if (file.name.endsWith(".txt")) await addItem(file.name.replace(/\.txt$/i, ""), await file.text());
  }
});

document.getElementById("btn-add-paste").addEventListener("click", async () => {
  const title = document.getElementById("paste-title").value.trim() || "Pasted Lesson";
  const text = document.getElementById("paste-text").value;
  if (!text.trim()) return;
  await addItem(title, text);
  document.getElementById("paste-text").value = "";
});

document.getElementById("btn-run-queue").addEventListener("click", async () => {
  for (const item of queue) {
    if (item.status === "queued" || item.status === "error") {
      await processItem(item);
    }
  }
});

document.getElementById("btn-known").addEventListener("click", async () => {
  const lang = document.getElementById("lang-select").value;
  const out = document.getElementById("known-output");
  out.textContent = "Checking...";
  try {
    const resp = await fetch(`/api/known-words?language=${encodeURIComponent(lang)}`);
    const data = await resp.json();
    out.textContent = resp.ok ? `${lang}: ${data.known_words} known words` : data.error;
  } catch (err) {
    out.textContent = err.message;
  }
});

document.getElementById("btn-export-log").addEventListener("click", () => {
  const blob = new Blob([JSON.stringify(queue, null, 2)], { type: "application/json" });
  const a = document.createElement("a");
  a.href = URL.createObjectURL(blob);
  a.download = "lingq_txt_upload_log.json";
  a.click();
});

loadPrefs();
