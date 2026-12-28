import { useEffect, useState } from 'react';
import { adminApi, setUnauthorizedHandler } from './adminApi';
import AdminLogin from './AdminLogin';
import AdminDashboard from './AdminDashboard';
import { usePageTitle } from '../hooks/usePageTitle';
import './admin.css';

export default function AdminPage() {
  usePageTitle('Painel de Administração');
  const [state, setState] = useState('loading'); // loading | out | in
  const [config, setConfig] = useState(null); // which sign-in methods the backend offers

  const check = () => adminApi.session()
    .then((r) => { setConfig(r); setState(r.authenticated ? 'in' : 'out'); })
    .catch(() => setState('out'));

  useEffect(() => { check(); }, []);
  useEffect(() => {
    if ('serviceWorker' in navigator) navigator.serviceWorker.register('/admin-sw.js', { scope: '/admin' }).catch(() => {});
  }, []);
  useEffect(() => {
    setUnauthorizedHandler(() => setState('out'));
    return () => setUnauthorizedHandler(null);
  }, []);

  // React 19 hoists this into <head>; the most restrictive robots rule wins, so
  // it overrides the site-wide "index, follow" for this page only.
  // The manifest and app tags live only on /admin, so the public site never installs as the admin app.
  const noindex = (
    <>
      <meta name="robots" content="noindex, nofollow" />
      <link rel="manifest" href="/admin.webmanifest" />
      <link rel="apple-touch-icon" href="/admin-icons/apple-touch-icon.png" />
      {/* Later than index.html's, so it wins: lets the safe-area insets reach the notch and home bar. */}
      <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
      <meta name="apple-mobile-web-app-capable" content="yes" />
      <meta name="apple-mobile-web-app-title" content="IB Painel" />
      <meta name="apple-mobile-web-app-status-bar-style" content="default" />
    </>
  );
  if (state === 'loading') return <>{noindex}<div className="admin-loading">A carregar…</div></>;
  if (state === 'out') return <>{noindex}<AdminLogin config={config} onSuccess={() => setState('in')} /></>;
  return <>{noindex}<AdminDashboard onLogout={() => setState('out')} /></>;
}
