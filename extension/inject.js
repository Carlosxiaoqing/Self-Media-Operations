// 运行在页面环境（MAIN world）：只「旁听」页面自己发出的数据接口请求的返回结果，
// 不主动发任何请求、不修改返回内容。截获后转交给 content.js。
(() => {
  if (window.__smoInjected) return;
  window.__smoInjected = true;

  const PATTERNS = [
    // 抖音
    /\/aweme\/v1\/web\/(tab\/feed|module\/feed|aweme\/post|aweme\/detail|general\/search|search\/item|comment\/list|user\/profile\/other|hot\/search)/,
    // 小红书
    /\/api\/sns\/web\/v\d\/(homefeed|feed|search\/notes|user_posted|comment\/page|comment\/sub\/page|user\/otherinfo)/,
  ];
  const wanted = (url) => typeof url === "string" && PATTERNS.some((p) => p.test(url));
  const emit = (url, payload) => {
    if (!payload || typeof payload !== "object") return;
    window.postMessage({ source: "smo-capture", url: new URL(url, location.href).href, payload }, location.origin);
  };

  // fetch
  const origFetch = window.fetch;
  window.fetch = async function (input, init) {
    const res = await origFetch.apply(this, arguments);
    try {
      const url = typeof input === "string" ? input : input && input.url;
      if (wanted(url)) res.clone().json().then((data) => emit(url, data)).catch(() => {});
    } catch (_) {}
    return res;
  };

  // XMLHttpRequest
  const origOpen = XMLHttpRequest.prototype.open;
  XMLHttpRequest.prototype.open = function (method, url) {
    this.__smoUrl = typeof url === "string" ? url : String(url);
    return origOpen.apply(this, arguments);
  };
  const origSend = XMLHttpRequest.prototype.send;
  XMLHttpRequest.prototype.send = function () {
    if (wanted(this.__smoUrl)) {
      this.addEventListener("load", () => {
        try {
          let data = null;
          if (this.responseType === "json") data = this.response;
          else if (this.responseType === "" || this.responseType === "text") data = JSON.parse(this.responseText);
          emit(this.__smoUrl, data);
        } catch (_) {}
      });
    }
    return origSend.apply(this, arguments);
  };
})();
