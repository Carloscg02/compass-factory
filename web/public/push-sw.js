/* Part of the service worker: shows that an answer is ready and opens its thread. */

/** The message arrives empty: what to show is asked to kband, with the session of this device. */
async function waiting() {
  const subscription = await self.registration.pushManager.getSubscription();
  const response = await fetch("/api/chat/notices", {
    method: "POST",
    headers: { "Content-Type": "application/json" },
    body: JSON.stringify({ endpoint: subscription.endpoint }),
    // Safari takes the permission away from a page that receives a message and shows nothing.
    signal: AbortSignal.timeout(3000),
  });
  return response.json();
}

async function show() {
  const found = await waiting().catch(() => []);
  const notices =
    Array.isArray(found) && found.length > 0
      ? found
      : [{ title: "kband", body: "Hay novedades en el chat.", thread_id: null, again: false }];
  for (const { title, body, thread_id, again } of notices) {
    await self.registration.showNotification(title, {
      body,
      icon: "/icon-192.png",
      tag: thread_id ?? "chat",
      renotify: !again,
      data: { path: thread_id ? `/chat/${thread_id}` : "/chat" },
    });
  }
}

async function open(path) {
  const windows = await self.clients.matchAll({ type: "window", includeUncontrolled: true });
  const there = windows.find((client) => new URL(client.url).pathname === path);
  try {
    if (there) return await there.focus();
    // Another page of kband may hold something half written.
    const chat = windows.find((client) => new URL(client.url).pathname.startsWith("/chat"));
    if (chat) return await (await chat.focus()).navigate(path);
  } catch {
    // A window this worker does not control cannot be moved.
  }
  return self.clients.openWindow(path);
}

self.addEventListener("push", (event) => event.waitUntil(show()));
self.addEventListener("notificationclick", (event) => {
  event.notification.close();
  event.waitUntil(open(event.notification.data.path));
});
