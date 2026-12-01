const DEFAULTS = { backend: "http://127.0.0.1:8000", token: "", enabled: true, stats: { works: 0, comments: 0, errors: 0 } };

async function getState() {
  return Object.assign({}, DEFAULTS, await chrome.storage.local.get(["backend", "token", "enabled", "stats"]));
}

async function bump(stats, delta) {
  for (const k of Object.keys(delta)) stats[k] = (stats[k] || 0) + delta[k];
  await chrome.storage.local.set({ stats });
  const total = stats.works + stats.comments;
  chrome.action.setBadgeText({ text: total > 999 ? "999+" : String(total || "") });
  chrome.action.setBadgeBackgroundColor({ color: stats.errors ? "#d97706" : "#16a34a" });
}

chrome.runtime.onMessage.addListener((msg) => {
  if (msg.type !== "capture") return;
  (async () => {
    const state = await getState();
    if (!state.enabled) return;
    try {
      const res = await fetch(`${state.backend}/api/capture`, {
        method: "POST",
        headers: { "Content-Type": "application/json", "X-SMO-Token": state.token || "" },
        body: JSON.stringify({ url: msg.url, payload: msg.payload, page_url: msg.page_url }),
      });
      const data = await res.json();
      if (!res.ok) throw new Error(JSON.stringify(data));
      await bump(state.stats, { works: (data.works_new || 0), comments: (data.comments_new || 0) });
    } catch (e) {
      console.warn("[采集助手] 发送失败，工作台是否已启动？", e);
      await bump(state.stats, { errors: 1 });
    }
  })();
});
