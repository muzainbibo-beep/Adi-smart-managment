"use strict";
// Network-only for account content; there is no CacheStorage of pages or records.
self.addEventListener("install", event => event.waitUntil(self.skipWaiting()));
self.addEventListener("activate", event => event.waitUntil(self.clients.claim()));
self.addEventListener("fetch", event => {
  const request = event.request;
  if (request.method !== "GET" || request.mode !== "navigate" ||
      new URL(request.url).origin !== self.location.origin) return;
  event.respondWith(fetch(request, { cache: "no-store" }).catch(() => new Response(
    '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><title>ADI Smart is offline</title><main><h1>Connection needed</h1><p>Reconnect to the app server, then reload. No work data is kept offline on this device.</p><p lang="ar" dir="rtl">اتّصل بسيرفر التطبيق وحمّل الصفحة من جديد.</p></main></html>',
    { status: 503, headers: { "Content-Type": "text/html; charset=utf-8", "Cache-Control": "no-store" } }
  )));
});
