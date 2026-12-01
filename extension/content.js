// 隔离环境：接收 inject.js 截获的数据，转发给后台 service worker。
window.addEventListener("message", (event) => {
  if (event.source !== window || !event.data || event.data.source !== "smo-capture") return;
  const { url, payload } = event.data;
  chrome.runtime.sendMessage({ type: "capture", url, payload, page_url: location.href }).catch(() => {});
});
