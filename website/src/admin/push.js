import { adminApi } from './adminApi';

export const pushSupported = () => 'serviceWorker' in navigator && 'PushManager' in window && 'Notification' in window;

function keyBytes(base64) {
  const b64 = (base64 + '='.repeat((4 - (base64.length % 4)) % 4)).replace(/-/g, '+').replace(/_/g, '/');
  return Uint8Array.from(atob(b64), (c) => c.charCodeAt(0));
}

export async function currentSubscription() {
  const reg = await navigator.serviceWorker.getRegistration('/admin');
  return reg ? reg.pushManager.getSubscription() : null;
}

// Throws 'denied' if she refuses permission, 'unavailable' if the server has no keys.
export async function enablePush() {
  if (await Notification.requestPermission() !== 'granted') throw new Error('denied');
  const { key } = await adminApi.pushKey().catch(() => { throw new Error('unavailable'); });
  const reg = await navigator.serviceWorker.ready;
  const sub = await reg.pushManager.subscribe({ userVisibleOnly: true, applicationServerKey: keyBytes(key) });
  await adminApi.pushSubscribe(sub.toJSON());
}

export async function disablePush() {
  const sub = await currentSubscription();
  if (!sub) return;
  await adminApi.pushUnsubscribe(sub.endpoint).catch(() => {});
  await sub.unsubscribe();
}
