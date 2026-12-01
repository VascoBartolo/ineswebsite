import { useEffect, useMemo, useState } from 'react';
import { adminApi } from './adminApi';
import EditBookingModal from './EditBookingModal';
import ConfirmModal from './ConfirmModal';
import Toast from './Toast';
import { whatsappUrl, payMessage } from '../utils/whatsapp';

const REGIME_LABEL = { presencial: 'Presencial', online: 'Online' };
const STATUS_LABEL = { pendente: 'Pendente', confirmado: 'Confirmado', revisao: 'Necessita Alteração', cancelado: 'Cancelado', aguarda_pagamento: 'A aguardar pagamento' };
const STATUS_CLS = { pendente: 'pend', confirmado: 'ok', revisao: 'rev', cancelado: 'canc', aguarda_pagamento: 'pend' };
const PAY_LABEL = { pending: 'A aguardar pagamento', authorized: 'Cativo', paid: 'Pago', refunded: 'Reembolsado', released: 'Cativação anulada', expired: 'Checkout expirado' };

function fmtDate(iso) {
  const d = new Date(iso + 'T00:00:00');
  return d.toLocaleDateString('pt-PT', { day: 'numeric', month: 'short', year: 'numeric' });
}
// capture_before is naive UTC from the API; shown in practice time.
function fmtDeadline(iso) {
  return new Date(iso + 'Z').toLocaleString('pt-PT', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Atlantic/Azores' });
}
function payLine(b) {
  let s = `${PAY_LABEL[b.payment_status] || b.payment_status}${b.payment_method_type ? ` (${b.payment_method_type})` : ''}`;
  if (b.payment_status === 'paid' && b.amount_refunded > 0) s += ` · reembolsado ${b.amount_refunded}€`;
  if (['pendente', 'revisao'].includes(b.status) && b.capture_before) s += ` · confirmar até ${fmtDeadline(b.capture_before)}`;
  if (b.status === 'aguarda_pagamento' && b.pay_deadline) s += ` · pagar até ${fmtDeadline(b.pay_deadline)}`;
  if (b.status === 'aguarda_pagamento' && b.pay_clicked_at) s += ` · clicou em pagar ${fmtDeadline(b.pay_clicked_at)}`;
  return s;
}
function payBadge(b) {
  if (b.regime !== 'online') return <span className="pill pres">Pagamento presencial</span>;
  return b.paid_in_full ? <span className="pill ok">Pago</span> : <span className="pill pend">Por pagar</span>;
}
function fmtDur(min) { const h = Math.floor(min / 60), m = min % 60; return h && m ? `${h}h${m}` : h ? `${h}h` : `${m}m`; }

const EMPTY_RESULT = { bookings: [], summary: {}, pagination: { total: 0, pages: 1, per_page: 30 } };

export default function BookingsTab() {
  const [filters, setFilters] = useState({ q: '', status: 'all', regime: 'all', payment: 'all', local_consulta: '', date_from: '', date_to: '' });
  const [searchQ, setSearchQ] = useState('');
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
  const queryKey = JSON.stringify({ ...filters, q: searchQ, page, order });
  const params = useMemo(() => {
    const { page: pg, order: ord, ...f } = JSON.parse(queryKey);
    const active = Object.fromEntries(Object.entries(f).filter(([, v]) => v && v !== 'all'));
    return { ...active, page: pg, per_page: 30, order: ord };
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

  // Sorting is applied server-side, so flipping it has to restart at page 1 —
  // page 3 of the old order is a different slice of the new one.
  const toggleOrder = () => {
    setOrder((o) => (o === 'desc' ? 'asc' : 'desc'));
    setPage(1);
  };

  const set = (k) => (e) => {
    setFilters((f) => ({ ...f, [k]: e.target.value }));
    setPage(1);
  };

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

  return (
    <div className="tab">
      <div className="filters">
        <div className="fld grow"><label htmlFor="bk-q">Pesquisar</label>
          <input id="bk-q" placeholder="Nome, email ou referência…" value={filters.q} onChange={set('q')} /></div>
        <div className="fld"><label htmlFor="bk-status">Estado</label>
          <select id="bk-status" value={filters.status} onChange={set('status')}>
            <option value="all">Todos</option><option value="pendente">Pendente</option><option value="confirmado">Confirmado</option><option value="revisao">Necessita Alteração</option><option value="cancelado">Cancelado</option>
          </select></div>
        <div className="fld"><label htmlFor="bk-regime">Regime</label>
          <select id="bk-regime" value={filters.regime} onChange={set('regime')}>
            <option value="all">Todos</option><option value="presencial">Presencial</option><option value="online">Online</option>
          </select></div>
        <div className="fld"><label htmlFor="bk-payment">Pagamento</label>
          <select id="bk-payment" value={filters.payment} onChange={set('payment')}>
            <option value="all">Todos</option><option value="pago">Pago</option><option value="por_pagar">Por pagar</option>
          </select></div>
        <div className="fld"><label htmlFor="bk-local">Local</label>
          <select id="bk-local" value={filters.local_consulta} onChange={set('local_consulta')}>
            <option value="">Todos</option>{locations.map((l) => <option key={l} value={l}>{l}</option>)}
          </select></div>
        <div className="fld"><label htmlFor="bk-from">De</label><input id="bk-from" type="date" value={filters.date_from} onChange={set('date_from')} /></div>
        <div className="fld"><label htmlFor="bk-to">Até</label><input id="bk-to" type="date" value={filters.date_to} onChange={set('date_to')} /></div>
      </div>

      <div className="tbl-actions">
        <button type="button" className="btn-add" onClick={() => setCreating(true)}>+ Nova marcação</button>
      </div>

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
                <td data-label="Consulta">{b.tipo_consulta}<div className="sub">{b.sujeito} · {b.idade}</div></td>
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
      {pendingDelete && (
        <ConfirmModal
          title="Eliminar marcação"
          body={`A marcação ${pendingDelete} será eliminada permanentemente. Esta ação não pode ser revertida.`}
          confirmLabel="Eliminar" danger busy={busyAction}
          onConfirm={remove}
          onCancel={() => setPendingDelete(null)}
        />
      )}
      <Toast toast={toast} onDone={() => setToast(null)} />
    </div>
  );
}
