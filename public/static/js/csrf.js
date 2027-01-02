/* Adds the server-issued CSRF token to same-origin browser fetch mutations. */
(() => {
  const meta = document.querySelector('meta[name="csrf-token"]');
  if (!meta) return;

  const token = meta.getAttribute("content") || "";
  if (!token || typeof window.fetch !== "function") return;

  const nativeFetch = window.fetch.bind(window);
  window.fetch = (input, init = {}) => {
    const requestUrl = input instanceof Request ? input.url : String(input);
    const url = new URL(requestUrl, window.location.href);
    if (url.origin !== window.location.origin) return nativeFetch(input, init);

    const requestMethod = input instanceof Request ? input.method : "GET";
    const method = String(init.method || requestMethod || "GET").toUpperCase();
    if (!["POST", "PUT", "PATCH", "DELETE"].includes(method)) {
      return nativeFetch(input, init);
    }

    const inheritedHeaders = input instanceof Request ? input.headers : undefined;
    const headers = new Headers(inheritedHeaders || undefined);
    new Headers(init.headers || {}).forEach((value, key) => headers.set(key, value));
    if (!headers.has("X-CSRFToken")) headers.set("X-CSRFToken", token);

    return nativeFetch(input, {
      ...init,
      headers,
      credentials: init.credentials || "same-origin",
    });
  };
})();
