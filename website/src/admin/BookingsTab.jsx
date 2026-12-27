import { useEffect, useMemo, useState } from 'react';
import { AnimatePresence } from 'framer-motion';
import { Ban, CalendarPlus, ChevronRight, Link2, Mail, MessageCircle, Phone, SlidersHorizontal, Trash2, Undo2, Video } from 'lucide-react';
import { adminApi } from './adminApi';
import EditBookingModal from './EditBookingModal';
import ConfirmModal from './ConfirmModal';
import Toast from './Toast';
import { whatsappUrl, payMessage } from '../utils/whatsapp';
import { REGIME_LABEL, STATUS_LABEL, STATUS_CLS, fmtDate, payLine, payBadge, fmtDur, groupByWhen, patientName } from './bookingFormat';
import Sheet from './Sheet';
import { useIsPhone } from './useIsPhone';
import Fab from './Fab';

const EMPTY_RESULT = { bookings: [], summary: {}, pagination: { total: 0, pages: 1, per_page: 30 } };

export default function BookingsTab({ onOpenClient, initialQuery = '' }) {
  const phone = useIsPhone();
  const [selected, setSelected] = useState(null);
  const [filtersOpen, setFiltersOpen] = useState(false);
  const [filters, setFilters] = useState({ q: initialQuery, status: 'all', regime: 'all', payment: 'all', local_consulta: '', date_from: '', date_to: '' });
  const [searchQ, setSearchQ] = useState(initialQuery);
  const [page, setPage] = useState(1);
  const [locations, setLocations] = useState([]);
  const [editing, setEditing] = useState(null);
  const [creating, setCreating] = useState(false);
  const [order, setOrder] = useState('desc');
  const [toast, setToast] = useState(null);
  const [pendingDelete, setPendingDelete] = useState(null);
  const [pendingCancel, setPendingCancel] = useState(null);
  const [notifyCancel, setNotifyCancel] = useState(true);
  const [cancelRefund, setCancelRefund] = useState({ on: true, amount: '' });
  const [pendingRefund, setPendingRefund] = useState(null);
  const [refund, setRefund] = useState({ amount: '', notify: true });
  const [busyAction, setBusyAction] = useState(false);
  const [reloadTick, setReloadTick] = useState(0);
  const [loaded, setLoaded] = useState({ key: null, result: EMPTY_RESULT });

  // Search runs once typing pauses, not on every keystroke.
  useEffect(() => {
    const t = setTimeout(() => setSearchQ(filters.q), 300);
    return () => clearTimeout(t);
  }, [filters.q]);

  // Keyed on content, so a keystroke that only changes the not-yet-debounced
  // search text does not refetch an identical query.
  const queryKey = JSON.stringify({ ...filters, q: searchQ, page, order, phone });
  const params = useMemo(() => {
    const { page: pg, order: ord, phone: ph, ...f } = JSON.parse(queryKey);
    const active = Object.fromEntries(Object.entries(f).filter(([, v]) => v && v !== 'all'));
    // shortcut: the phone groups one page of 100 by date, enough for a small
    // practice; past that the older ones are on the next page.
    return { ...active, page: pg, per_page: ph ? 100 : 30, order: ord };
  }, [queryKey]);
  const requestKey = `${queryKey}#${reloadTick}`;

  useEffect(() => {
    // Aborting the superseded request means a slow, stale response can never
    // overwrite the results for what is on screen now.
    const ctrl = new AbortController();
    adminApi.bookings(params, { signal: ctrl.signal })
      .then((result) => setLoaded({ key: requestKey, result }))
      .catch((e) => {
        if (e.name === 'AbortError') return;
        setLoaded((l) => ({ ...l, key: requestKey }));
        setToast({ message: 'Não foi possível carregar as marcações.', tone: 'err' });
      });
    return () => ctrl.abort();
  }, [params, requestKey]);
  useEffect(() => { adminApi.locations().then((r) => setLocations(r.locations)).catch(() => {}); }, []);

  const loading = loaded.key !== requestKey;
  const data = loaded.result;
  const pagination = data.pagination || EMPTY_RESULT.pagination;
  const load = () => setReloadTick((t) => t + 1);
  const activeFilters = ['status', 'regime', 'payment', 'local_consulta', 'date_from', 'date_to']
    .filter((k) => filters[k] && filters[k] !== 'all').length;
  const clearFilters = () => {
    setFilters((f) => ({ ...f, status: 'all', regime: 'all', payment: 'all', local_consulta: '', date_from: '', date_to: '' }));
    setPage(1);
  };
  // Actions from the details sheet close it first, so the confirm dialog is on top.
  const fromSheet = (fn) => (b) => { setSelected(null); fn(b); };

  // Sorting is applied server-side, so flipping it has to restart at page 1 —
  // page 3 of the old order is a different slice of the new one.
  const toggleOrder = () => {
    setOrder((o) => (o === 'desc' ? 'asc' : 'desc'));
    setPage(1);
  };

  const setVal = (k, v) => {
    setFilters((f) => ({ ...f, [k]: v }));
    setPage(1);
  };
  const set = (k) => (e) => setVal(k, e.target.value);

  // Cancel and delete differ only in the call and the wording; both confirm in a
  // dialog, report through a toast, and reload on success.
  const runAction = async (ref, call, done, failed, clear) => {
    setBusyAction(true);
    try {
      await call(ref);
      clear(null);
      setToast({ message: done, tone: 'ok' });
      load();
    } catch (e) {
      setToast({ message: e?.body?.message ? `${failed} ${e.body.message}` : failed, tone: 'err' });
    } finally {
      setBusyAction(false);
    }
  };

  const openCancel = (b) => {
    setNotifyCancel(true);
    setCancelRefund({ on: true, amount: String(b.refundable) });
    setPendingCancel(b);
  };
  const cancelRefundOn = pendingCancel?.refundable > 0 && cancelRefund.on;
  const cancel = () => runAction(
    pendingCancel.reference,
    (ref) => adminApi.cancelBooking(ref, notifyCancel, cancelRefundOn, cancelRefundOn ? Number(cancelRefund.amount) : null),
    `Marcação ${pendingCancel.reference} cancelada.`,
    `Não foi possível cancelar a marcação ${pendingCancel.reference}.`,
    setPendingCancel,
  );

  const openRefund = (b) => {
    setRefund({ amount: String(b.refundable), notify: true });
    setPendingRefund(b);
  };
  const issueRefund = () => runAction(
    pendingRefund.reference, (ref) => adminApi.refundBooking(ref, Number(refund.amount), refund.notify),
    `Reembolso de ${refund.amount}€ emitido para ${pendingRefund.reference}.`,
    `Não foi possível reembolsar ${pendingRefund.reference}.`,
    setPendingRefund,
  );

  const copyLink = async (ref) => {
    let url;
    try {
      ({ url } = await adminApi.paymentLink(ref));
      await navigator.clipboard.writeText(url);
      setToast({ message: `Link de pagamento de ${ref} copiado.`, tone: 'ok' });
    } catch {
      // Safari may refuse the clipboard after an await: let her copy it by hand.
      if (url) window.prompt('Link de pagamento', url);
      else setToast({ message: `Não foi possível obter o link de ${ref}.`, tone: 'err' });
    }
  };

  const sendWhatsApp = async (b) => {
    // Opened during the click, so the popup blocker allows it; filled in once the link arrives.
    const win = window.open('', '_blank');
    try {
      const { url } = await adminApi.paymentLink(b.reference);
      win.location.href = whatsappUrl(b.contacto, payMessage(b, url));
    } catch {
      win?.close();
      setToast({ message: `Não foi possível obter o link de ${b.reference}.`, tone: 'err' });
    }
  };

  const remove = () => runAction(
    pendingDelete, adminApi.deleteBooking,
    `Marcação ${pendingDelete} eliminada.`,
    `Não foi possível eliminar a marcação ${pendingDelete}.`,
    setPendingDelete,
  );

  // The same choices fill the desktop filter row (selects) and the phone's
  // filters sheet (tap chips: a native select inside a sheet is clumsy on a phone).
  const choices = [
    ['status', 'Estado', STATUS_OPTS],
    ['regime', 'Regime', REGIME_OPTS],
    ['payment', 'Pagamento', PAY_OPTS],
    ['local_consulta', 'Local', [['', 'Todos'], ...locations.map((l) => [l, l])]],
  ];
  const dates = (
    <>
        <div className="fld"><label htmlFor="bk-from">De</label><input id="bk-from" type="date" value={filters.date_from} onChange={set('date_from')} /></div>
        <div className="fld"><label htmlFor="bk-to">Até</label><input id="bk-to" type="date" value={filters.date_to} onChange={set('date_to')} /></div>
    </>
  );
  const moreFilters = (
    <>
      {choices.map(([k, label, opts]) => (
        <div className="fld" key={k}><label htmlFor={`bk-${k}`}>{label}</label>
          <select id={`bk-${k}`} value={filters[k]} onChange={set(k)}>
            {opts.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
          </select></div>
      ))}
      {dates}
    </>
  );

  return (
    <div className="tab">
      {phone ? (
        <div className="filters filters-phone">
        <div className="fld grow"><label htmlFor="bk-q">Pesquisar</label>
          <input id="bk-q" placeholder="Nome, email ou referência…" value={filters.q} onChange={set('q')} /></div>
          <button type="button" className="btn-filter" onClick={() => setFiltersOpen(true)} aria-label="Filtros">
            <SlidersHorizontal size={18} aria-hidden="true" />{activeFilters > 0 && <span className="badge">{activeFilters}</span>}
          </button>
        </div>
      ) : (
        <div className="filters">
        <div className="fld grow"><label htmlFor="bk-q">Pesquisar</label>
          <input id="bk-q" placeholder="Nome, email ou referência…" value={filters.q} onChange={set('q')} /></div>
        {moreFilters}
        </div>
      )}
      <AnimatePresence>
      {phone && filtersOpen && (
        <Sheet title="Filtros" onClose={() => setFiltersOpen(false)}
               footer={<div className="modal-actions"><button type="button" className="btn-ghost btn-tone t-neutral" onClick={clearFilters}>Limpar</button><button type="button" className="btn-red" onClick={() => setFiltersOpen(false)}>Ver {data.summary.count || 0} marcações</button></div>}>
          {choices.map(([k, label, opts]) => (
            <ChipGroup key={k} label={label} value={filters[k]} options={opts} onChange={(v) => setVal(k, v)} />
          ))}
          <div className="sheet-grid">{dates}</div>
        </Sheet>
      )}
      </AnimatePresence>

      <div className="tbl-actions">
        <Fab label="Nova marcação" onClick={() => setCreating(true)} />
      </div>

      {phone ? (
        <div className="bk-groups">
          {groupByWhen(data.bookings).map((g) => (
            <section key={g.label} className="bk-group">
              <h4>{g.label}</h4>
              <ul className="bk-cards">
                {g.rows.map((b) => (
                  <li key={b.reference}>
                    <button type="button" className={`bk-card${b.status === 'cancelado' ? ' row-canc' : ''}`} onClick={() => setSelected(b)}>
                      <span className="bk-when"><b>{b.slot_time}</b><small>{g.label === 'Hoje' || g.label === 'Amanhã' ? fmtDur(b.duration_minutes) : fmtDate(b.slot_date)}</small></span>
                      <span className="bk-main">
                        <span className="bk-name">{patientName(b)}</span>
                        <span className="sub">{b.tipo_consulta}{b.children?.length ? ` · ${b.nome}` : ''}</span>
                        <span className="bk-chips">
                          <span className={`pill ${STATUS_CLS[b.status] || 'ok'}`}>{STATUS_LABEL[b.status] || b.status}</span>
                          <span className={`pill ${b.regime === 'online' ? 'onl' : 'pres'}`}>{REGIME_LABEL[b.regime] || b.regime}</span>
                          {b.regime === 'online' && !b.paid_in_full && b.status !== 'cancelado' && <span className="pill pend">Por pagar</span>}
                        </span>
                      </span>
                      <ChevronRight size={18} className="bk-chev" aria-hidden="true" />
                    </button>
                  </li>
                ))}
              </ul>
            </section>
          ))}
          {!loading && data.bookings.length === 0 && <p className="empty">Sem marcações para estes filtros.</p>}
        </div>
      ) : (
      <div className="table-wrap">
        <table className="adm-table">
          <thead><tr>
            <th>Ref.</th>
            <th>
              <button type="button" className="th-sort" onClick={toggleOrder}
                      title={order === 'desc' ? 'Mais recentes primeiro' : 'Mais antigas primeiro'}>
                Data / Hora <span className="th-arrow">{order === 'desc' ? '↓' : '↑'}</span>
              </button>
            </th>
            <th>Cliente</th><th>Consulta</th><th>Regime / Local</th><th>Preço</th><th>Estado</th><th>Ações</th>
          </tr></thead>
          <tbody>
            {data.bookings.map((b) => (
              <tr key={b.reference} className={b.status === 'cancelado' ? 'row-canc' : ''}>
                <td data-label="Ref." className="ref">{b.reference}</td>
                <td data-label="Data">{fmtDate(b.slot_date)}<div className="sub">{b.slot_time} · {fmtDur(b.duration_minutes)}</div></td>
                <td data-label="Cliente">{b.nome}<div className="sub">{b.email} · {b.contacto}</div></td>
                <td data-label="Consulta">{b.tipo_consulta}<div className="sub">{b.children?.length ? `${patientName(b)} · ` : ''}{b.sujeito} · {b.idade}</div></td>
                <td data-label="Regime"><span className={`pill ${b.regime === 'online' ? 'onl' : 'pres'}`}>{REGIME_LABEL[b.regime] || b.regime}</span>{b.local_consulta && <div className="sub">{b.local_consulta}</div>}</td>
                <td data-label="Preço">{Number(b.price).toFixed(0)}€<div>{payBadge(b)}</div>{b.payment_status && <div className="sub">{payLine(b)}</div>}</td>
                <td data-label="Estado"><span className={`pill ${STATUS_CLS[b.status] || 'ok'}`}>{STATUS_LABEL[b.status] || b.status}</span></td>
                <td data-label="Ações"><div className="acts">
                  <button type="button" className="ic" title="Editar" aria-label={`Editar ${b.reference}`} onClick={() => setEditing(b)}>✎</button>
                  {b.status !== 'cancelado' && <button type="button" className="ic" title="Cancelar" aria-label={`Cancelar ${b.reference}`} onClick={() => openCancel(b)}>⊘</button>}
                  {b.status === 'aguarda_pagamento' && b.payment_status === 'pending' && <button type="button" className="ic" title="Copiar link de pagamento" aria-label={`Copiar link de pagamento ${b.reference}`} onClick={() => copyLink(b.reference)}>🔗</button>}
                  {b.status === 'aguarda_pagamento' && b.payment_link && <button type="button" className="ic" title="Enviar link por WhatsApp" aria-label={`Enviar link de pagamento por WhatsApp ${b.reference}`} onClick={() => sendWhatsApp(b)}>💬</button>}
                  {b.refundable > 0 && <button type="button" className="ic" title="Reembolsar" aria-label={`Reembolsar ${b.reference}`} onClick={() => openRefund(b)}>↩</button>}
                  <button type="button" className="ic" title="Eliminar" aria-label={`Eliminar ${b.reference}`} onClick={() => setPendingDelete(b.reference)}>🗑</button>
                </div></td>
              </tr>
            ))}
            {!loading && data.bookings.length === 0 && <tr><td colSpan="8" className="empty">Sem marcações para estes filtros.</td></tr>}
          </tbody>
        </table>
      </div>
      )}

      <div className="adm-foot">
        <span>{data.summary.count || 0} marcações · {data.summary.confirmed_count || 0} confirmadas</span>
        <span>Faturado no período: <strong>{Number(data.summary.faturado || 0).toFixed(0)}€</strong></span>
      </div>

      {pagination.pages > 1 && (
        <div className="pagination">
          <button type="button" disabled={page <= 1} onClick={() => setPage((p) => p - 1)}>← Anterior</button>
          <span>Página {page} de {pagination.pages}</span>
          <button type="button" disabled={page >= pagination.pages} onClick={() => setPage((p) => p + 1)}>Seguinte →</button>
        </div>
      )}

      <AnimatePresence>
      {selected && (
        <Sheet title={`${fmtDate(selected.slot_date)} · ${selected.slot_time}`} onClose={() => setSelected(null)}
               footer={(
                 <div className="sheet-actions">
                   <button type="button" className="btn-red" onClick={() => fromSheet(setEditing)(selected)}>Editar</button>
                 </div>
               )}>
          <BookingDetails b={selected} onOpenClient={onOpenClient && selected.client ? () => { setSelected(null); onOpenClient(selected.client.id); } : null} />
          <div className="sheet-more">
            {selected.status !== 'cancelado' && <button type="button" className="btn-ghost btn-tone t-warn" onClick={() => fromSheet(openCancel)(selected)}><Ban size={16} aria-hidden="true" />Cancelar marcação</button>}
            {selected.status === 'aguarda_pagamento' && selected.payment_status === 'pending' && <button type="button" className="btn-ghost btn-tone t-link" onClick={() => copyLink(selected.reference)}><Link2 size={16} aria-hidden="true" />Copiar link de pagamento</button>}
            {selected.status === 'aguarda_pagamento' && selected.payment_link && <button type="button" className="btn-ghost btn-tone t-wa" onClick={() => sendWhatsApp(selected)}><MessageCircle size={16} aria-hidden="true" />Enviar link por WhatsApp</button>}
            {selected.refundable > 0 && <button type="button" className="btn-ghost btn-tone t-refund" onClick={() => fromSheet(openRefund)(selected)}><Undo2 size={16} aria-hidden="true" />Reembolsar</button>}
            <button type="button" className="btn-ghost btn-tone t-danger" onClick={() => { setSelected(null); setPendingDelete(selected.reference); }}><Trash2 size={16} aria-hidden="true" />Eliminar</button>
          </div>
        </Sheet>
      )}
      </AnimatePresence>
      <AnimatePresence>
      {editing && (
        <EditBookingModal
          booking={editing} locations={locations}
          onClose={() => setEditing(null)}
          onRefund={() => { const b = editing; setEditing(null); openRefund(b); }}
          onSaved={() => {
            const ref = editing.reference;
            setEditing(null);
            setToast({ message: `Marcação ${ref} atualizada.`, tone: 'ok' });
            load();
          }}
        />
      )}
      </AnimatePresence>
      <AnimatePresence>
      {creating && (
        <EditBookingModal
          create locations={locations}
          onClose={() => setCreating(false)}
          onSaved={() => {
            setCreating(false);
            setPage(1);
            setToast({ message: 'Marcação criada.', tone: 'ok' });
            load();
          }}
        />
      )}
      </AnimatePresence>
      <AnimatePresence>
      {pendingCancel && (
        <ConfirmModal
          title="Cancelar marcação"
          body={`A marcação ${pendingCancel.reference} será cancelada.${pendingCancel.payment_status === 'authorized' ? ' A cativação do pagamento será anulada.' : ''}`}
          confirmLabel="Cancelar marcação" cancelLabel="Voltar" danger busy={busyAction}
          onConfirm={cancel}
          onCancel={() => setPendingCancel(null)}
        >
          {pendingCancel.regime === 'online' ? (
            <label className="modal-check">
              <input type="checkbox" checked={notifyCancel} onChange={(e) => setNotifyCancel(e.target.checked)} disabled={busyAction} />
              Notificar o cliente por email
            </label>
          ) : <p className="modal-note">Presencial: o cliente não recebe emails. Contacte-o diretamente.</p>}
          {pendingCancel.refundable > 0 && (
            <>
              <label className="modal-check">
                <input type="checkbox" checked={cancelRefund.on} disabled={busyAction}
                       onChange={(e) => setCancelRefund((r) => ({ ...r, on: e.target.checked }))} />
                Reembolsar o cliente
              </label>
              {cancelRefund.on && (
                <div className="fld"><label htmlFor="cancel-amount">Valor a reembolsar (máx. {pendingCancel.refundable}€)</label>
                  <input id="cancel-amount" type="number" min="0.01" step="0.01" max={pendingCancel.refundable}
                         value={cancelRefund.amount} disabled={busyAction}
                         onChange={(e) => setCancelRefund((r) => ({ ...r, amount: e.target.value }))} /></div>
              )}
            </>
          )}
        </ConfirmModal>
      )}
      </AnimatePresence>
      <AnimatePresence>
      {pendingRefund && (
        <ConfirmModal
          title="Reembolsar"
          body={`Reembolso para ${pendingRefund.nome} (${pendingRefund.reference}), para o meio de pagamento utilizado.${pendingRefund.status !== 'cancelado' ? ' A marcação será cancelada.' : ''} Esta ação não pode ser revertida.`}
          confirmLabel="Reembolsar" cancelLabel="Voltar" danger busy={busyAction}
          onConfirm={issueRefund}
          onCancel={() => setPendingRefund(null)}
        >
          <div className="fld"><label htmlFor="refund-amount">Valor (máx. {pendingRefund.refundable}€)</label>
            <input id="refund-amount" type="number" min="0.01" step="0.01" max={pendingRefund.refundable}
                   value={refund.amount} disabled={busyAction}
                   onChange={(e) => setRefund((r) => ({ ...r, amount: e.target.value }))} /></div>
          <label className="modal-check">
            <input type="checkbox" checked={refund.notify} disabled={busyAction}
                   onChange={(e) => setRefund((r) => ({ ...r, notify: e.target.checked }))} />
            Notificar o cliente por email
          </label>
        </ConfirmModal>
      )}
      </AnimatePresence>
      <AnimatePresence>
      {pendingDelete && (
        <ConfirmModal
          title="Eliminar marcação"
          body={`A marcação ${pendingDelete} será eliminada permanentemente. Esta ação não pode ser revertida.`}
          confirmLabel="Eliminar" danger busy={busyAction}
          onConfirm={remove}
          onCancel={() => setPendingDelete(null)}
        />
      )}
      </AnimatePresence>
      <Toast toast={toast} onDone={() => setToast(null)} />
    </div>
  );
}

// Read-only summary of a booking, for the phone's details sheet.
function BookingDetails({ b, onOpenClient }) {
  const phone = (b.client?.contacto || b.contacto || '').replace(/\s+/g, '');
  const email = b.client?.email || b.email;
  // Read from the calendar event, like the edit dialog, so a Meet changed in Google shows here.
  const hasMeet = b.regime === 'online' && b.status === 'confirmado';
  const [meet, setMeet] = useState({ ref: null, url: '' });
  useEffect(() => {
    if (!hasMeet) return;
    let live = true;
    adminApi.meetLink(b.reference).then((r) => { if (live) setMeet({ ref: b.reference, url: r.url || '' }); }).catch(() => {});
    return () => { live = false; };
  }, [hasMeet, b.reference]);
  const meetUrl = hasMeet && meet.ref === b.reference ? meet.url : '';
  return (
    <div className="bk-detail">
      <div className="bk-chips">
        <span className={`pill ${STATUS_CLS[b.status] || 'ok'}`}>{STATUS_LABEL[b.status] || b.status}</span>
        <span className={`pill ${b.regime === 'online' ? 'onl' : 'pres'}`}>{REGIME_LABEL[b.regime] || b.regime}</span>
        {payBadge(b)}
      </div>
      <dl className="dl">
        <dt>Cliente</dt>
        <dd>
          {onOpenClient ? <button type="button" className="link" onClick={onOpenClient}>{b.client.nome || b.nome}</button> : b.nome}
          {b.client_mismatch && <span className="sub">No formulário: {b.nome} · {b.contacto}</span>}
        </dd>
        {b.children?.length > 0 && <><dt>Criança(s)</dt><dd>{patientName(b)} <span className="sub">{b.idade}</span></dd></>}
        {!b.children?.length && b.idade && <><dt>Idade</dt><dd>{b.idade}</dd></>}
        <dt>Consulta</dt><dd>{b.tipo_consulta}<span className="sub">{fmtDur(b.duration_minutes)}{b.is_first === true ? ' · Primeira' : b.is_first === false ? ' · Seguimento' : ''}</span></dd>
        {b.local_consulta && <><dt>Local</dt><dd>{b.local_consulta}</dd></>}
        <dt>Preço</dt><dd>{Number(b.price).toFixed(0)}€{b.payment_status && <span className="sub">{payLine(b)}</span>}</dd>
        {meetUrl && <><dt>Meet</dt><dd><a className="link" href={meetUrl} target="_blank" rel="noopener noreferrer">{meetUrl.replace(/^https:\/\//, '')}</a></dd></>}
        <dt>Ref.</dt><dd className="ref">{b.reference}</dd>
      </dl>
      {meetUrl && <a className="btn-ghost btn-tone t-meet btn-block" href={meetUrl} target="_blank" rel="noopener noreferrer"><Video size={17} aria-hidden="true" />Entrar no Google Meet</a>}
      <div className="contact-row">
        {phone && <a className="btn-ghost btn-tone t-call" href={`tel:${phone}`}><Phone size={16} aria-hidden="true" />Ligar</a>}
        {phone && <a className="btn-ghost btn-tone t-wa" href={whatsappUrl(phone, '')} target="_blank" rel="noopener noreferrer"><MessageCircle size={16} aria-hidden="true" />WhatsApp</a>}
        {email && <a className="btn-ghost btn-tone t-mail" href={`mailto:${email}`}><Mail size={16} aria-hidden="true" />Email</a>}
      </div>
      {b.status !== 'cancelado' && (
        <a className="btn-ghost btn-tone t-cal btn-block" href={adminApi.calendarUrl(b.reference)}>
          <CalendarPlus size={16} aria-hidden="true" />Adicionar ao calendário do telemóvel
        </a>
      )}
      {b.contexto && <p className="bk-context"><span className="fld-label">Contexto (indicado pelo cliente)</span>{b.contexto}</p>}
    </div>
  );
}

const STATUS_OPTS = [['all', 'Todos'], ['pendente', 'Pendente'], ['confirmado', 'Confirmado'], ['revisao', 'Necessita Alteração'], ['cancelado', 'Cancelado']];
const REGIME_OPTS = [['all', 'Todos'], ['presencial', 'Presencial'], ['online', 'Online']];
const PAY_OPTS = [['all', 'Todos'], ['pago', 'Pago'], ['por_pagar', 'Por pagar']];

// One-tap choice row for the phone's filters sheet.
function ChipGroup({ label, value, options, onChange }) {
  return (
    <div className="chip-fld" role="group" aria-label={label}>
      <span className="fld-label">{label}</span>
      <div className="chip-row">
        {options.map(([v, l]) => (
          <button key={v} type="button" aria-pressed={value === v} className={`chip-opt${value === v ? ' on' : ''}`}
                  onClick={() => onChange(v)}>{l}</button>
        ))}
      </div>
    </div>
  );
}
