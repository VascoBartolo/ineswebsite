import { useCallback, useEffect, useState } from 'react';
import { AnimatePresence } from 'framer-motion';
import { Baby, CalendarPlus, Mail, MessageCircle, Pencil, Phone, Trash2 } from 'lucide-react';
import { adminApi } from './adminApi';
import Sheet from './Sheet';
import ClientForm from './ClientForm';
import EditBookingModal from './EditBookingModal';
import ConfirmModal from './ConfirmModal';
import { whatsappUrl } from '../utils/whatsapp';
import { REGIME_LABEL, STATUS_LABEL, STATUS_CLS, fmtDate, patientName, practiceToday } from './bookingFormat';

const EMPTY_CHILD = { nome: '', data_nascimento: '' };
const CHILD_ERRORS = { empty_field: 'Preencha o nome.', invalid_data_nascimento: 'Data de nascimento inválida.' };

function BookingRow({ b, onOpen }) {
  return (
    <li>
      <button type="button" className={`cl-bk${b.status === 'cancelado' ? ' row-canc' : ''}`} onClick={() => onOpen(b)}>
        <span className="bk-main">
          <b>{fmtDate(b.slot_date)} · {b.slot_time}</b>
          <span className="sub">{b.tipo_consulta} · {patientName(b)} · {REGIME_LABEL[b.regime] || b.regime} · {Number(b.price).toFixed(0)}€</span>
        </span>
        <span className={`pill ${STATUS_CLS[b.status] || 'ok'}`}>{STATUS_LABEL[b.status] || b.status}</span>
      </button>
    </li>
  );
}

export default function ClientSheet({ id, onClose, onChanged, onToast }) {
  const [client, setClient] = useState(null);
  const [error, setError] = useState(false);
  const [editing, setEditing] = useState(false);
  const [child, setChild] = useState(null); // {id?, nome, data_nascimento} while the child form is open
  const [childErr, setChildErr] = useState('');
  const [booking, setBooking] = useState(null); // booking being edited, or 'new'
  const [confirm, setConfirm] = useState(null); // {kind: 'client'|'child', child?}
  const [busy, setBusy] = useState(false);

  const load = useCallback(() => adminApi.client(id)
    .then((r) => { setClient(r.client); setError(false); })
    .catch(() => setError(true)), [id]);
  useEffect(() => { load(); }, [load]);
  const changed = (message) => { load(); onChanged(); if (message) onToast({ message, tone: 'ok' }); };

  const saveChild = async (e) => {
    e.preventDefault();
    setBusy(true); setChildErr('');
    const data = { nome: child.nome, data_nascimento: child.data_nascimento || null };
    try {
      if (child.id) await adminApi.editChild(id, child.id, data);
      else await adminApi.createChild(id, data);
      setChild(null);
      changed(child.id ? 'Dados do filho atualizados.' : 'Filho adicionado.');
    } catch (ex) {
      setChildErr(CHILD_ERRORS[ex?.body?.error] || 'Não foi possível guardar.');
    } finally { setBusy(false); }
  };

  const runConfirm = async () => {
    setBusy(true);
    try {
      if (confirm.kind === 'client') {
        await adminApi.deleteClient(id);
        onChanged(); onToast({ message: 'Cliente eliminado.', tone: 'ok' }); onClose();
        return;
      }
      await adminApi.deleteChild(id, confirm.child.id);
      setConfirm(null);
      changed('Filho removido.');
    } catch (ex) {
      const inUse = ex?.body?.error === 'has_bookings' || ex?.body?.error === 'child_has_bookings';
      onToast({ message: inUse ? 'Tem marcações associadas: não pode ser eliminado.' : 'Não foi possível eliminar.', tone: 'err' });
      setConfirm(null);
    } finally { setBusy(false); }
  };

  // While a dialog sits on top, Escape and the backdrop belong to it, not the sheet.
  const overlay = editing || booking || confirm;
  const title = client ? (client.nome || 'Por completar') : 'Cliente';
  const today = practiceToday();
  const upcoming = client?.bookings.filter((b) => b.slot_date >= today).reverse() || [];
  const past = client?.bookings.filter((b) => b.slot_date < today) || [];
  const phone = (client?.contacto || '').replace(/\s+/g, '');

  return (
    <>
    <Sheet title={title} onClose={overlay ? () => {} : onClose}>
      {error && <p className="empty">Não foi possível carregar o cliente.</p>}
      {!client && !error && <p className="empty">A carregar…</p>}
      {client && (
        <div className="cl-profile">
          {client.por_completar && (
            <p className="note-warn">Falta o nome do adulto responsável (marcação antiga feita para um bebé). Toque em <strong>Editar</strong> para completar.</p>
          )}
          <p className="cl-contact">{client.email}{client.contacto && <> · {client.contacto}</>}</p>
          <div className="contact-row">
            {phone && <a className="btn-ghost btn-tone t-call" href={`tel:${phone}`}><Phone size={16} aria-hidden="true" />Ligar</a>}
            {phone && <a className="btn-ghost btn-tone t-wa" href={whatsappUrl(phone, '')} target="_blank" rel="noopener noreferrer"><MessageCircle size={16} aria-hidden="true" />WhatsApp</a>}
            <a className="btn-ghost btn-tone t-mail" href={`mailto:${client.email}`}><Mail size={16} aria-hidden="true" />Email</a>
            <button type="button" className="btn-ghost btn-tone t-neutral" onClick={() => setEditing(true)}><Pencil size={16} aria-hidden="true" />Editar</button>
          </div>
          {client.notas && <p className="bk-context"><span className="fld-label">Notas</span>{client.notas}</p>}

          <button type="button" className="btn-red btn-block" onClick={() => setBooking('new')}>
            <CalendarPlus size={18} aria-hidden="true" />Nova marcação
          </button>

          <section className="cl-section">
            <h4>Filhos</h4>
            {client.children.length === 0 && !child && <p className="sub">Sem filhos registados.</p>}
            <ul className="cl-kids">
              {client.children.map((k) => (
                <li key={k.id}>
                  <Baby size={18} aria-hidden="true" />
                  <span className="bk-main">
                    <span>{k.nome}</span>
                    <span className="sub">{k.idade_meses != null ? `${k.idade_meses} meses · nasceu a ${fmtDate(k.data_nascimento)}` : 'Data de nascimento por indicar'}</span>
                  </span>
                  <button type="button" className="ic" aria-label={`Editar ${k.nome}`} onClick={() => { setChildErr(''); setChild({ id: k.id, nome: k.nome, data_nascimento: k.data_nascimento || '' }); }}><Pencil size={15} /></button>
                  <button type="button" className="ic" aria-label={`Remover ${k.nome}`} onClick={() => setConfirm({ kind: 'child', child: k })}><Trash2 size={15} /></button>
                </li>
              ))}
            </ul>
            {child ? (
              <form className="cl-child-form" onSubmit={saveChild}>
                <div className="fld"><label htmlFor="ch-nome">Nome</label>
                  <input id="ch-nome" value={child.nome} onChange={(e) => setChild((c) => ({ ...c, nome: e.target.value }))} required /></div>
                <div className="fld"><label htmlFor="ch-dn">Data de nascimento</label>
                  <input id="ch-dn" type="date" max={today} value={child.data_nascimento} onChange={(e) => setChild((c) => ({ ...c, data_nascimento: e.target.value }))} /></div>
                {childErr && <p className="modal-err" role="alert">{childErr}</p>}
                <div className="modal-actions">
                  <button type="button" className="btn-ghost btn-tone t-neutral" onClick={() => setChild(null)} disabled={busy}>Cancelar</button>
                  <button type="submit" className="btn-red" disabled={busy}>{busy ? 'A guardar…' : 'Guardar'}</button>
                </div>
              </form>
            ) : (
              <button type="button" className="btn-ghost btn-tone t-call btn-block" onClick={() => { setChildErr(''); setChild(EMPTY_CHILD); }}>+ Adicionar filho</button>
            )}
          </section>

          <section className="cl-section">
            <h4>Próximas marcações</h4>
            {upcoming.length ? <ul className="cl-bks">{upcoming.map((b) => <BookingRow key={b.reference} b={b} onOpen={setBooking} />)}</ul>
              : <p className="sub">Nenhuma marcação futura.</p>}
          </section>
          {past.length > 0 && (
            <section className="cl-section">
              <h4>Histórico</h4>
              <ul className="cl-bks">{past.map((b) => <BookingRow key={b.reference} b={b} onOpen={setBooking} />)}</ul>
            </section>
          )}

          <section className="cl-section">
            <h4>Plano de acompanhamento</h4>
            <p className="sub">Brevemente: os planos ficam associados aqui ao cliente.</p>
          </section>

          {client.booking_count === 0 && (
            <button type="button" className="btn-ghost btn-tone t-danger btn-block" onClick={() => setConfirm({ kind: 'client' })}>Eliminar cliente</button>
          )}
        </div>
      )}
    </Sheet>

      <AnimatePresence>
      {editing && (
        <ClientForm client={client} onClose={() => setEditing(false)}
                    onSaved={() => { setEditing(false); changed('Cliente atualizado.'); }} />
      )}
      </AnimatePresence>
      <AnimatePresence>
      {booking && (
        <EditBookingModal
          create={booking === 'new'} booking={booking === 'new' ? undefined : booking} client={client}
          onClose={() => setBooking(null)}
          onSaved={() => { const created = booking === 'new'; setBooking(null); changed(created ? 'Marcação criada.' : 'Marcação atualizada.'); }}
        />
      )}
      </AnimatePresence>
      <AnimatePresence>
      {confirm && (
        <ConfirmModal
          title={confirm.kind === 'client' ? 'Eliminar cliente' : 'Remover filho'}
          body={confirm.kind === 'client'
            ? `${client.nome || client.email} será eliminado. Esta ação não pode ser revertida.`
            : `${confirm.child.nome} será removido do perfil. Esta ação não pode ser revertida.`}
          confirmLabel="Eliminar" danger busy={busy}
          onConfirm={runConfirm} onCancel={() => setConfirm(null)}
        />
      )}
      </AnimatePresence>
    </>
  );
}
