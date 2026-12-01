const $ = (id) => document.getElementById(id);
async function load() {
  const s = Object.assign({ backend: "http://127.0.0.1:8000", token: "", enabled: true, stats: {} },
    await chrome.storage.local.get(["backend", "token", "enabled", "stats"]));
  $("backend").value = s.backend;
  $("token").value = s.token;
  $("enabled").checked = s.enabled;
  for (const k of ["works", "comments", "errors"]) $(k).textContent = s.stats[k] || 0;
  try {
    const r = await fetch(`${s.backend}/api/ping`, { headers: { "X-SMO-Token": s.token || "" } });
    $("status").textContent = r.ok ? "已连接" : (r.status === 401 || r.status === 403 ? "口令不对" : "异常");
    $("status").className = r.ok ? "ok" : "bad";
  } catch (_) {
    $("status").textContent = "未启动";
    $("status").className = "bad";
  }
}
$("save").onclick = async () => {
  const backend = $("backend").value.trim().replace(/\/$/, "");
  const origin = new URL(backend).origin;
  // 连接服务器（非本机）时需要授权插件访问这个地址
  if (!/^http:\/\/(127\.0\.0\.1|localhost)(:\d+)?$/.test(origin)) {
    const ok = await chrome.permissions.request({ origins: [origin + "/*"] });
    if (!ok) { $("status").textContent = "未授权访问该地址"; return; }
  }
  await chrome.storage.local.set({ backend, token: $("token").value.trim(), enabled: $("enabled").checked });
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
