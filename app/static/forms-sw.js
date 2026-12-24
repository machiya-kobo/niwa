// forms-sw.js: Niwa's own part of the service worker, loaded by /sw.js next to the shared core, which leaves form posts
// alone. A form goes to the server as it is. When the server can't be reached, the page that sent it is told (niwa.js
// shows "Needs a connection" at the form) and stays as it was, with what was typed: a 204 answer keeps a browser on its
// page. When no page answers, the Offline page shows instead of the browser's own error page.
self.addEventListener("fetch", (e) => {
  const req = e.request;
  const url = new URL(req.url);
  if (req.method !== "POST" || req.mode !== "navigate" || url.origin !== self.location.origin) return;
  e.respondWith(fetch(req).catch(() => notSent(url.pathname)));
});

async function notSent(path) {
  const pages = await self.clients.matchAll({ type: "window" });
  const told = (page) => new Promise((ok, no) => {
    const ch = new MessageChannel();
    ch.port1.onmessage = ok;
    page.postMessage({ type: "NOT_SENT", path }, [ch.port2]);
    setTimeout(no, 1000);
  });
  try {
    await Promise.any(pages.map(told));
    return new Response(null, { status: 204 });
  } catch (err) {
    return (await caches.match("/offline")) || Response.error();
  }
}
