const BASE = '/api/admin';

// AdminPage registers this so an expired session, hit from any tab or modal,
// returns to the login screen instead of failing silently.
let onUnauthorized = null;
export function setUnauthorizedHandler(fn) { onUnauthorized = fn; }

async function req(path, options = {}) {
  const res = await fetch(BASE + path, {
    credentials: 'include',
    headers: { 'Content-Type': 'application/json' },
    ...options,
  });
  if (res.status === 401) {
    // A wrong password is also a 401; that is the login form's to report.
    if (path !== '/login') onUnauthorized?.();
    throw new Error('unauthorized');
  }
  const body = await res.json().catch(() => ({}));
  if (!res.ok) {
    // Carry the parsed body along: callers need the server's field-level detail
    // (e.g. which required fields were missing), not just the error code.
    const err = new Error(body.error || 'request_failed');
    err.body = body;
    throw err;
  }
  return body;
}

export const adminApi = {
  session: () => req('/session'),
  login: (password) => req('/login', { method: 'POST', body: JSON.stringify({ password }) }),
  logout: () => req('/logout', { method: 'POST' }),
  bookings: (params, options) => req('/bookings?' + new URLSearchParams(params).toString(), options),
  locations: () => req('/locations'),
  stats: (params) => req('/stats?' + new URLSearchParams(params).toString()),
  createBooking: (data) => req('/bookings', { method: 'POST', body: JSON.stringify(data) }),
  editBooking: (ref, data) => req(`/bookings/${ref}`, { method: 'PUT', body: JSON.stringify(data) }),
  cancelBooking: (ref, notify = true, refund = false, amount = null) =>
    req(`/bookings/${ref}/cancel`, { method: 'POST', body: JSON.stringify({ notify, refund, amount }) }),
  refundBooking: (ref, amount, notify = true) =>
    req(`/bookings/${ref}/refund`, { method: 'POST', body: JSON.stringify({ amount, notify }) }),
  deleteBooking: (ref) => req(`/bookings/${ref}`, { method: 'DELETE' }),
  paymentLink: (ref) => req(`/bookings/${ref}/payment-link`),
  newPaymentLink: (ref) => req(`/bookings/${ref}/payment-link`, { method: 'POST' }),
  emailPaymentLink: (ref) => req(`/bookings/${ref}/payment-link/email`, { method: 'POST' }),
  meetLink: (ref) => req(`/bookings/${ref}/meet-link`),
  // A plain link (not fetch), so the phone hands the .ics to its calendar app.
  calendarUrl: (ref) => `/api/admin/bookings/${encodeURIComponent(ref)}/calendar.ics`,
  clients: (q, page = 1) => req('/clients?' + new URLSearchParams({ ...(q && { q }), page }).toString()),
  client: (id) => req(`/clients/${id}`),
  createClient: (data) => req('/clients', { method: 'POST', body: JSON.stringify(data) }),
  editClient: (id, data) => req(`/clients/${id}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteClient: (id) => req(`/clients/${id}`, { method: 'DELETE' }),
  createChild: (id, data) => req(`/clients/${id}/children`, { method: 'POST', body: JSON.stringify(data) }),
  editChild: (id, childId, data) => req(`/clients/${id}/children/${childId}`, { method: 'PUT', body: JSON.stringify(data) }),
  deleteChild: (id, childId) => req(`/clients/${id}/children/${childId}`, { method: 'DELETE' }),
  pushKey: () => req('/push/key'),
  pushSubscribe: (sub) => req('/push/subscribe', { method: 'POST', body: JSON.stringify(sub) }),
  pushUnsubscribe: (endpoint) => req('/push/unsubscribe', { method: 'POST', body: JSON.stringify({ endpoint }) }),
};
