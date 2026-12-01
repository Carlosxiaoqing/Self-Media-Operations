const $ = (id) => document.getElementById(id);
async function load() {
  const s = Object.assign({ backend: "http://127.0.0.1:8000", enabled: true, stats: {} },
    await chrome.storage.local.get(["backend", "enabled", "stats"]));
  $("backend").value = s.backend;
  $("enabled").checked = s.enabled;
  for (const k of ["works", "comments", "errors"]) $(k).textContent = s.stats[k] || 0;
  try {
    const r = await fetch(`${s.backend}/api/ping`);
    $("status").textContent = r.ok ? "已连接" : "异常";
    $("status").className = r.ok ? "ok" : "bad";
  } catch (_) {
    $("status").textContent = "未启动";
    $("status").className = "bad";
  }
}
$("save").onclick = async () => {
  await chrome.storage.local.set({ backend: $("backend").value.replace(/\/$/, ""), enabled: $("enabled").checked });
  load();
};
$("enabled").onchange = () => chrome.storage.local.set({ enabled: $("enabled").checked });
$("reset").onclick = async () => {
  await chrome.storage.local.set({ stats: { works: 0, comments: 0, errors: 0 } });
  chrome.action.setBadgeText({ text: "" });
  load();
};
$("open").onclick = () => chrome.tabs.create({ url: $("backend").value });
load();
