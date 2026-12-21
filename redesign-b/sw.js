// Service worker del panel de gestión SENA: solo atiende notificaciones push.
self.addEventListener('push', event => {
  let data = {};
  try { data = event.data ? event.data.json() : {}; } catch (e) {}
  const title = data.title || 'Nueva solicitud SENA';
  const options = {
    body: data.body || '',
    icon: '../Logo.jpg',
    data: { url: data.url || 'https://jorgecotera.github.io/redesign-b/gestion-asesoria-sena.html' }
  };
  event.waitUntil(self.registration.showNotification(title, options));
});

self.addEventListener('notificationclick', event => {
  event.notification.close();
  const url = (event.notification.data && event.notification.data.url) || 'https://jorgecotera.github.io/redesign-b/gestion-asesoria-sena.html';
  event.waitUntil(
    clients.matchAll({ type: 'window', includeUncontrolled: true }).then(list => {
      for (const client of list) { if (client.url === url && 'focus' in client) return client.focus(); }
      return clients.openWindow(url);
    })
  );
});
