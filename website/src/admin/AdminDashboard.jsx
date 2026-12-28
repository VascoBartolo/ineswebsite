import { useDeferredValue, useState } from 'react';
import { motion } from 'framer-motion';
import { BarChart3, CalendarDays, Users } from 'lucide-react';
import { adminApi } from './adminApi';
import BookingsTab from './BookingsTab';
import ClientsTab from './ClientsTab';
import StatsTab from './StatsTab';
import AppControls from './AppControls';
import Toast from './Toast';

const TABS = [
  { id: 'clients', label: 'Clientes', Icon: Users },
  { id: 'bookings', label: 'Marcações', Icon: CalendarDays },
  { id: 'stats', label: 'Estatísticas', Icon: BarChart3 },
];

export default function AdminDashboard({ onLogout }) {
  const [tab, setTab] = useState('bookings');
  // The pill moves on the urgent render; the heavy tab content follows in a deferred one.
  const shownTab = useDeferredValue(tab);
  const [toast, setToast] = useState(null);
  // A tapped notification opens /admin?ref=…: that booking, found through the search.
  const [ref] = useState(() => {
    const r = new URLSearchParams(window.location.search).get('ref');
    if (r) window.history.replaceState(null, '', '/admin');
    return r || '';
  });
  // A booking's "Ver cliente" switches tabs and opens that profile.
  const [openClient, setOpenClient] = useState(null);
  const showClient = (id) => { setOpenClient(id); setTab('clients'); };

  const logout = async () => {
    const r = await adminApi.logout().catch(() => ({}));
    // A Microsoft session is ended there too; the tenant then returns to /admin.
    if (r.logout_url) window.location.assign(r.logout_url); else onLogout();
  };

  return (
    <div className="admin">
      <header className="admin-top">
        <div className="admin-brand">
          <img src="/images/vermelho-128.webp" alt="IB Nutrição" />
          <div>
            <span className="admin-brand-name">IB Nutrição</span>
            <small>Painel de Administração</small>
          </div>
        </div>
        <div className="admin-top-actions">
          <AppControls onToast={setToast} />
          <button className="admin-logout" onClick={logout}>Terminar sessão</button>
        </div>
      </header>

      <div className="admin-tabs" role="tablist" aria-label="Secções do painel">
        {/* One pill moved by a CSS transition: it stays on the GPU while the new tab renders. */}
        <span className="tab-pill" aria-hidden="true" style={{ '--i': TABS.findIndex((t) => t.id === tab) }} />
        {TABS.map((t) => (
          <button
            key={t.id}
            type="button"
            role="tab"
            id={`admin-tab-${t.id}`}
            aria-selected={tab === t.id}
            aria-controls="admin-panel"
            className={tab === t.id ? 'on' : ''}
            onClick={() => { setTab(t.id); setOpenClient(null); }}
          >
            <span className="tab-label"><t.Icon className="tab-icon" size={20} aria-hidden="true" />{t.label}</span>
          </button>
        ))}
      </div>

      <motion.div
          key={shownTab}
          id="admin-panel"
          role="tabpanel"
          aria-labelledby={`admin-tab-${shownTab}`}
          initial={{ opacity: 0 }}
          animate={{ opacity: 1 }}
          transition={{ duration: 0.16, ease: 'easeOut' }}
        >
          {shownTab === 'bookings' ? <BookingsTab onOpenClient={showClient} initialQuery={ref} />
            : shownTab === 'clients' ? <ClientsTab openId={openClient} />
            : <StatsTab />}
        </motion.div>
      <Toast toast={toast} onDone={() => setToast(null)} />
    </div>
  );
}
