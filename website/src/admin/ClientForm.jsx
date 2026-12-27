import { useState } from 'react';
import { adminApi } from './adminApi';
import Sheet from './Sheet';

const ERRORS = {
  email_taken: 'Já existe um cliente com este email.',
  invalid_email: 'Email inválido.',
  empty_field: 'Preencha o nome.',
  field_too_long: 'Texto demasiado longo.',
};

// Create a client, or edit one when `client` is given.
export default function ClientForm({ client, onClose, onSaved }) {
  const [form, setForm] = useState({
    nome: client?.nome || '', email: client?.email || '', contacto: client?.contacto || '', notas: client?.notas || '',
  });
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const set = (k) => (e) => setForm((f) => ({ ...f, [k]: e.target.value }));

  const save = async (e) => {
    e.preventDefault();
    setBusy(true); setErr('');
    try {
      const res = client ? await adminApi.editClient(client.id, form) : await adminApi.createClient(form);
      onSaved(res.client);
    } catch (ex) {
      setErr(ERRORS[ex?.body?.error] || 'Não foi possível guardar.');
      setBusy(false);
    }
  };

  return (
    <Sheet title={client ? 'Editar cliente' : 'Novo cliente'} onClose={busy ? () => {} : onClose}>
      <form className="sheet-grid" onSubmit={save} id="client-form">
        <div className="fld"><label htmlFor="cf-nome">Nome (adulto responsável)</label>
          <input id="cf-nome" value={form.nome} onChange={set('nome')} autoComplete="off" required={!client} /></div>
        <div className="fld"><label htmlFor="cf-email">Email</label>
          <input id="cf-email" type="email" inputMode="email" value={form.email} onChange={set('email')} required /></div>
        <div className="fld"><label htmlFor="cf-contacto">Telefone</label>
          <input id="cf-contacto" type="tel" inputMode="tel" value={form.contacto} onChange={set('contacto')} /></div>
        <div className="fld"><label htmlFor="cf-notas">Notas (só para si)</label>
          <textarea id="cf-notas" rows={3} value={form.notas} onChange={set('notas')} /></div>
        {err && <p className="modal-err" role="alert">{err}</p>}
        <div className="modal-actions">
          <button type="button" className="btn-ghost btn-tone t-neutral" onClick={onClose} disabled={busy}>Cancelar</button>
          <button type="submit" className="btn-red" disabled={busy}>{busy ? 'A guardar…' : 'Guardar'}</button>
        </div>
      </form>
    </Sheet>
  );
}
