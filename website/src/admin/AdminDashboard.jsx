import { useState } from 'react';
import { motion, AnimatePresence } from 'framer-motion';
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
    try { await adminApi.logout(); } finally { onLogout(); }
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
            {tab === t.id && (
              <motion.span
                layoutId="admin-tab-pill"
                className="tab-pill"
                aria-hidden="true"
                transition={{ type: 'spring', stiffness: 420, damping: 34 }}
              />
            )}
            <span className="tab-label"><t.Icon className="tab-icon" size={20} aria-hidden="true" />{t.label}</span>
          </button>
        ))}
      </div>

      <AnimatePresence mode="wait">
        <motion.div
          key={tab}
          id="admin-panel"
          role="tabpanel"
          aria-labelledby={`admin-tab-${tab}`}
          initial={{ opacity: 0, y: 10 }}
          animate={{ opacity: 1, y: 0 }}
          exit={{ opacity: 0, y: -10 }}
          transition={{ duration: 0.22, ease: [0.22, 1, 0.36, 1] }}
        >
          {tab === 'bookings' ? <BookingsTab onOpenClient={showClient} initialQuery={ref} />
            : tab === 'clients' ? <ClientsTab openId={openClient} />
            : <StatsTab />}
        </motion.div>
      </AnimatePresence>
      <Toast toast={toast} onDone={() => setToast(null)} />
    </div>
  );
}
