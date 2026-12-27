import { useEffect, useState } from 'react';
import { AnimatePresence } from 'framer-motion';
import { ChevronRight, Search } from 'lucide-react';
import { adminApi } from './adminApi';
import ClientSheet from './ClientSheet';
import ClientForm from './ClientForm';
import Toast from './Toast';
import Fab from './Fab';
import { fmtDate } from './bookingFormat';

export default function ClientsTab({ openId }) {
  const [q, setQ] = useState('');
  const [searchQ, setSearchQ] = useState('');
  const [clients, setClients] = useState(null);
  const [error, setError] = useState(false);
  const [open, setOpen] = useState(openId ?? null);
  const [creating, setCreating] = useState(false);
  const [toast, setToast] = useState(null);
  const [tick, setTick] = useState(0);
  const reload = () => setTick((t) => t + 1);

  useEffect(() => {
    const t = setTimeout(() => setSearchQ(q.trim()), 300);
    return () => clearTimeout(t);
  }, [q]);
  useEffect(() => {
    let live = true;
    adminApi.clients(searchQ)
      .then((r) => { if (live) { setClients(r.clients); setError(false); } })
      .catch(() => { if (live) setError(true); });
    return () => { live = false; };
  }, [searchQ, tick]);

  return (
    <div className="tab">
      <div className="filters filters-phone">
        <div className="fld grow search-fld">
          <label htmlFor="cl-q">Pesquisar</label>
          <Search size={16} className="search-ic" aria-hidden="true" />
          <input id="cl-q" type="search" placeholder="Nome, email, telefone ou filho…" value={q} onChange={(e) => setQ(e.target.value)} />
        </div>
      </div>
      <div className="tbl-actions">
        <Fab label="Novo cliente" onClick={() => setCreating(true)} />
      </div>

      {error && <p className="empty">Não foi possível carregar os clientes.</p>}
      {!clients && !error && <p className="empty">A carregar…</p>}
      {clients && (
        <ul className="cl-list">
          {clients.map((c) => (
            <li key={c.id}>
              <button type="button" className="cl-card" onClick={() => setOpen(c.id)}>
                <span className="cl-avatar" aria-hidden="true">{(c.nome || c.email)[0].toUpperCase()}</span>
                <span className="bk-main">
                  <span className="bk-name">{c.nome || <em className="muted">Por completar</em>}</span>
                  <span className="sub">{c.nome ? c.email : `${c.email} · falta o nome do responsável`}</span>
                  {c.children.length > 0 && (
                    <span className="bk-chips">{c.children.map((k) => <span key={k.id} className="chip">{k.nome}</span>)}</span>
                  )}
                  <span className="bk-chips">
                    {c.por_completar && <span className="pill rev">Por completar</span>}
                    {c.pendentes > 0 && <span className="pill pend">{c.pendentes} pendente{c.pendentes > 1 ? 's' : ''}</span>}
                    {c.por_pagar > 0 && <span className="pill canc">Por pagar</span>}
                    {c.next_booking && <span className="sub">Próxima: {fmtDate(c.next_booking.slot_date)} · {c.next_booking.slot_time}</span>}
                  </span>
                </span>
                <ChevronRight size={18} className="bk-chev" aria-hidden="true" />
              </button>
            </li>
          ))}
          {clients.length === 0 && <li className="empty">{searchQ ? 'Nenhum cliente encontrado.' : 'Ainda não há clientes.'}</li>}
        </ul>
      )}

      <AnimatePresence>
      {open != null && (
        <ClientSheet id={open} onClose={() => setOpen(null)} onChanged={reload} onToast={setToast} />
      )}
      </AnimatePresence>
      <AnimatePresence>
      {creating && (
        <ClientForm
          onClose={() => setCreating(false)}
          onSaved={(c) => { setCreating(false); reload(); setOpen(c.id); setToast({ message: 'Cliente criado.', tone: 'ok' }); }}
        />
      )}
      </AnimatePresence>
      <Toast toast={toast} onDone={() => setToast(null)} />
    </div>
  );
}
