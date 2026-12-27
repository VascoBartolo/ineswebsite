import { useEffect, useRef, useState } from 'react';
import { Search, Trash2 } from 'lucide-react';
import { adminApi } from './adminApi';
import { useDialogFocus } from './useDialogFocus';
import ModalFrame from './ModalFrame';
import { CLINICS, CONSULTATION_TYPE_GROUPS, ALL_CONSULTATION_TYPE_IDS } from '../constants/booking';
import { whatsappUrl, payMessage, fmtPracticeDateTime } from '../utils/whatsapp';
import { practiceToday } from './bookingFormat';

const FIELDS = [
  ['nome', 'Nome', 'text'], ['email', 'Email', 'email'], ['contacto', 'Contacto', 'text'],
  ['idade', 'Idade', 'text'], ['sujeito', 'Sujeito', 'sujeito'], ['tipo_consulta', 'Tipo de consulta', 'consulta'],
  ['slot_date', 'Data', 'date'], ['slot_time', 'Hora', 'time'], ['price', 'Preço (€)', 'number'],
];

// The same two subjects the public form offers; any other stored value is kept
// as its own option (see unlistedSujeito) so opening the modal never rewrites it.
const SUJEITO_OPTIONS = [['adulto', 'Adulto'], ['bebé', 'Bebé / Criança']];

// Labels for every field the server can report as missing, so the error names
// what the admin sees on screen rather than the column name.
const LABELS = {
  ...Object.fromEntries(FIELDS.map(([k, label]) => [k, label])),
  regime: 'Regime', duration_minutes: 'Duração', local_consulta: 'Local', status: 'Estado',
  is_first: 'Primeira / Seguimento',
};

// Turns the server's validation answer into a sentence naming the field as it
// appears on screen.
function saveErrorMessage(body) {
  const name = LABELS[body?.field] || body?.field;
  switch (body?.error) {
    case 'missing_fields':
      return `Preencha: ${(body.fields || []).map((f) => LABELS[f] || f).join(', ')}.`;
    case 'empty_field':
      return `Preencha: ${name}.`;
    case 'invalid_email':
      return 'Email inválido.';
    case 'field_too_long':
      return `${name}: texto demasiado longo.`;
    case 'invalid_criancas':
    case 'invalid_crianca_nome':
      return 'Indique o nome de cada bebé.';
    case 'invalid_data_nascimento':
      return 'Data de nascimento inválida (não pode ser no futuro).';
    case 'invalid_fields':
      return 'Verifique a data, a hora, a duração e o preço.';
    case 'capture_failed':
      return 'Não foi possível cobrar o pagamento (a cativação pode ter expirado), pelo que a marcação não foi confirmada.';
    case 'payments_unavailable':
      return 'Os pagamentos online não estão configurados.';
    case 'payment_error':
      return `Não foi possível criar o link de pagamento${body.message ? `: ${body.message}` : '.'}`;
    default:
      if (body?.error?.startsWith('invalid_') && name) return `Valor inválido em: ${name}.`;
      return 'Não foi possível guardar.';
  }
}

// A blank booking. Price is deliberately left empty: defaulting it would let a
// consultation be saved at the wrong price without anyone choosing one.
const EMPTY = {
  nome: '', email: '', contacto: '', idade: '', sujeito: '', tipo_consulta: '',
  slot_date: '', slot_time: '', price: '', regime: 'presencial',
  duration_minutes: 60, local_consulta: '', status: 'confirmado', is_first: '', paid_manually: false,
};

// Same rule as the public form and compute_price: online is always 50€; presencial
// is 55€ for a first consultation, 50€ otherwise; +10€ for two siblings.
// 60 min for a first, 45 for a follow-up.
function withDefaults(f, nKids = 1) {
  const price = (f.regime === 'online' ? 50 : f.is_first === 'true' ? 55 : 50) + (nKids === 2 ? 10 : 0);
  const duration = f.is_first === 'true' ? 60 : f.is_first === 'false' ? 45 : f.duration_minutes;
  return { ...f, price, duration_minutes: duration };
}

// Whole months from birth to the consultation day, as the server computes for the public form.
function monthsOld(birth, on) {
  const [by, bm, bd] = birth.split('-').map(Number);
  const [y, m, d] = on.split('-').map(Number);
  return (y - by) * 12 + (m - bm) - (d < bd ? 1 : 0);
}

// "6 meses / 8 meses" on the consultation day (today until a date is set); null when a birth date is missing.
function kidsAge(kids, on) {
  const day = on || practiceToday();
  return kids.length && kids.every((k) => k.data_nascimento)
    ? kids.map((k) => `${monthsOld(k.data_nascimento, day)} meses`).join(' / ') : null;
}

// What a new booking for this client starts with: the parent's details, and the
// youngest child (else the parent as an adult, with the age of the last adult booking).
function fromClient(c, f) {
  const base = { ...f, nome: c.nome || '', email: c.email, contacto: c.contacto || '' };
  const youngest = [...c.children].sort((a, b) => (b.data_nascimento || '').localeCompare(a.data_nascimento || ''))[0];
  // Twins share the youngest birth date: both come along (at most 2).
  const picked = youngest?.data_nascimento
    ? c.children.filter((k) => k.data_nascimento === youngest.data_nascimento).slice(0, 2) : youngest ? [youngest] : [];
  if (picked.length) return [{ ...base, sujeito: 'bebé', idade: kidsAge(picked, f.slot_date) || '' }, picked.map((k) => k.id)];
  const lastAdult = (c.bookings || []).find((b) => (b.sujeito || '').toLowerCase() === 'adulto' && b.idade);
  return [{ ...base, sujeito: 'adulto', idade: lastAdult?.idade || '' }, []];
}

const OTHER_LOCAL = '__outro';

export default function EditBookingModal({ booking, client: givenClient, create = false, locations = [], onClose, onSaved, onRefund }) {
  // The client whose children can be picked: given by the profile, or fetched for the booking.
  const [client, setClient] = useState(givenClient || null);
  const [initial] = useState(() => (create && givenClient ? fromClient(givenClient, EMPTY) : null));
  const [childIds, setChildIds] = useState(() => (create ? initial?.[1] || [] : (booking.children || []).map((k) => k.id)));
  const [form, setForm] = useState(() => {
    const base = create ? initial?.[0] || EMPTY : booking;
    // A <select> holds strings; is_first travels as true/false/null.
    return { ...base, is_first: base.is_first === true ? 'true' : base.is_first === false ? 'false' : '' };
  });
  // A new booking from the Marcações tab first finds its client, or is typed in as a new one.
  const [manual, setManual] = useState(false);
  const [clientQ, setClientQ] = useState('');
  const [matches, setMatches] = useState([]);
  const [otherLocal, setOtherLocal] = useState(false);
  // A new client's baby (or twins), whose profiles the booking creates.
  const [newKids, setNewKids] = useState([{ nome: '', data_nascimento: '' }]);
  const [busy, setBusy] = useState(false);
  const [err, setErr] = useState('');
  const [askSend, setAskSend] = useState(false);
  const [payLink, setPayLink] = useState(false);
  const [linkUrl, setLinkUrl] = useState('');
  const [linkBooking, setLinkBooking] = useState(booking);
  const [copied, setCopied] = useState(false);
  const [reissued, setReissued] = useState('');
  const [linkBusy, setLinkBusy] = useState(false);
  const [linkMsg, setLinkMsg] = useState('');
  const [meetLink, setMeetLink] = useState('');
  const withLink = create && payLink && form.regime === 'online';
  const presencial = form.regime !== 'online';
  const unpaidLink = !create && booking.payment_link && booking.status === 'aguarda_pagamento';
  // Once the link exists the booking is saved, so any close must refresh the list.
  const close = linkUrl || reissued ? onSaved : onClose;

  const copy = async (url) => {
    try { await navigator.clipboard.writeText(url); setCopied(true); } catch { /* the field stays selectable */ }
  };
  const openWhatsApp = (url) => window.open(whatsappUrl(form.contacto, payMessage(linkBooking, url)), '_blank', 'noopener');
  const reissue = async () => {
    setLinkBusy(true); setLinkMsg(''); setCopied(false);
    try {
      const res = await adminApi.newPaymentLink(booking.reference);
      setReissued(res.url); setLinkBooking(res.booking);
    } catch (e) {
      setLinkMsg(e?.body?.error === 'already_paid' ? 'O cliente acabou de pagar: não é preciso um novo link.' : 'Não foi possível gerar um novo link.');
    } finally { setLinkBusy(false); }
  };
  const emailLink = async () => {
    setLinkBusy(true); setLinkMsg('');
    try { await adminApi.emailPaymentLink(booking.reference); setLinkMsg('Email enviado ao cliente.'); }
    catch { setLinkMsg('Não foi possível enviar o email.'); }
    finally { setLinkBusy(false); }
  };
  const kids = client?.children || [];
  const isBaby = (form.sujeito || '').toLowerCase() === 'bebé';
  const babyManual = create && manual && !client && isBaby;
  const bookedKids = client ? kids.filter((x) => childIds.includes(x.id)) : newKids;
  const set = (k) => (e) => setForm((f) => {
    const next = { ...f, [k]: e.target.value };
    // A new booking's ages follow the consultation day.
    if (create && k === 'slot_date' && isBaby) next.idade = kidsAge(bookedKids, next.slot_date) || f.idade;
    // Only a new booking is priced automatically; an existing one keeps what was agreed.
    return create && ['tipo_consulta', 'regime', 'is_first'].includes(k)
      ? withDefaults(next, client ? childIds.length : babyManual ? newKids.length : 0) : next;
  });
  const changeKids = (next) => {
    setNewKids(next);
    setForm((f) => {
      const g = { ...f, idade: kidsAge(next, f.slot_date) || f.idade };
      return f.price === '' ? g : withDefaults(g, next.length);
    });
  };
  // Who the consultation is for: the parent (adult) or up to two of their children.
  const choosePatient = (ids, adult) => {
    setChildIds(ids);
    setForm((f) => {
      const lastAdult = (client?.bookings || []).find((b) => (b.sujeito || '').toLowerCase() === 'adulto' && b.idade);
      const next = { ...f, sujeito: adult ? 'adulto' : 'bebé' };
      if (!create) return next;
      next.idade = adult ? (isBaby ? lastAdult?.idade || '' : f.idade)
        : kidsAge(kids.filter((k) => ids.includes(k.id)), f.slot_date) || f.idade;
      // A price not chosen yet stays blank, as for any new booking.
      return f.price === '' ? next : withDefaults(next, ids.length);
    });
  };
  const toggleKid = (id) => {
    const ids = childIds.includes(id) ? childIds.filter((x) => x !== id) : [...childIds, id].slice(-2);
    choosePatient(ids, ids.length === 0);
  };
  const pickClient = async (id) => {
    try {
      const { client: c } = await adminApi.client(id);
      const [f, ids] = fromClient(c, form);
      setClient(c); setForm(f); setChildIds(ids); setClientQ(''); setMatches([]);
    } catch { setErr('Não foi possível carregar o cliente.'); }
  };
  const findClient = create && !client && !manual;
  useEffect(() => {
    if (!findClient || clientQ.trim().length < 2) return;
    let live = true;
    const t = setTimeout(() => {
      adminApi.clients(clientQ.trim()).then((r) => { if (live) setMatches(r.clients.slice(0, 6)); }).catch(() => {});
    }, 250);
    return () => { live = false; clearTimeout(t); };
  }, [findClient, clientQ]);

  useEffect(() => {
    if (givenClient || create || !booking.client) return;
    let live = true;
    adminApi.client(booking.client.id).then((r) => { if (live) setClient(r.client); }).catch(() => {});
    return () => { live = false; };
  }, [givenClient, create, booking]);
  const dialogRef = useRef(null);
  useDialogFocus(dialogRef);

  // The Meet lives on the Google Calendar event, so it is fetched when the booking is opened.
  useEffect(() => {
    if (create || booking.regime !== 'online' || booking.status !== 'confirmado') return;
    let live = true;
    adminApi.meetLink(booking.reference).then((r) => { if (live && r.url) setMeetLink(r.url); }).catch(() => {});
    return () => { live = false; };
  }, [create, booking]);

  // Escape closes the modal, matching the backdrop click. Ignored mid-save so a
  // stray keypress cannot dismiss the dialog while a request is in flight.
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape' && !busy) close(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [busy, close]);

  // A booking may already hold a type this list no longer offers (an older name,
  // or one typed by hand). Show it as its own option so opening the modal cannot
  // silently rewrite it.
  const currentType = form.tipo_consulta ?? '';
  const unlistedType = currentType && !ALL_CONSULTATION_TYPE_IDS.includes(currentType) ? currentType : null;
  const currentSujeito = form.sujeito ?? '';
  const unlistedSujeito = currentSujeito && !SUJEITO_OPTIONS.some(([v]) => v === currentSujeito) ? currentSujeito : null;

  // A one-off location is still possible through "Outro local…".
  const localOptions = [...new Set([...CLINICS, ...locations, ...(form.local_consulta ? [form.local_consulta] : [])])];

  // Always writes to the DB and reconciles the Google Calendar; `notify` decides
  // whether the client is emailed the details.
  const save = async (notify) => {
    setBusy(true); setErr('');
    const payload = {
      ...form,
      // Blank stays blank, so the server reports it missing; Number('') would save 0€.
      price: form.price === '' ? '' : Number(form.price),
      duration_minutes: Number(form.duration_minutes),
      // '' means "not recorded" and must stay null, not collapse to false.
      is_first: form.is_first === '' ? null : form.is_first === 'true',
      paid_manually: !!form.paid_manually,
      notify,
      payment_link: withLink,
      // Children are only sent once the client's list is known, so none is dropped unseen.
      ...(client && { client_id: client.id, child_ids: isBaby ? childIds : [] }),
      // The server creates the parent's and the babies' profiles from these.
      ...(babyManual && { criancas: newKids }),
    };
    try {
      if (create) {
        const res = await adminApi.createBooking(payload);
        // Keep the modal open so she can copy the link to send it.
        if (res.payment_url) { setLinkUrl(res.payment_url); setLinkBooking(res.booking); setBusy(false); return; }
      } else await adminApi.editBooking(booking.reference, payload);
      onSaved();
    } catch (e) {
      setErr(saveErrorMessage(e?.body));
      setBusy(false); setAskSend(false);
    }
  };

  return (
    // A click on the backdrop itself closes (Escape is the keyboard equivalent);
    // inert mid-save, like Escape, so a stray click cannot discard edits in flight.
    <ModalFrame onDismiss={() => { if (!busy) close(); }}
                role="dialog" aria-modal="true" aria-labelledby="edit-modal-title" ref={dialogRef}>
        <h3 id="edit-modal-title">{create ? 'Nova marcação' : `Editar ${booking.reference}`}</h3>
        <div className="modal-body">
        {findClient && (
          <div className="em-find">
            <div className="fld search-fld"><label htmlFor="em-find">Cliente</label>
              <Search size={16} className="search-ic" aria-hidden="true" />
              <input id="em-find" type="search" placeholder="Procurar por nome, email ou filho…" autoComplete="off"
                     value={clientQ} onChange={(e) => setClientQ(e.target.value)} /></div>
            {clientQ.trim().length >= 2 && (
              <ul className="em-matches">
                {matches.map((c) => (
                  <li key={c.id}><button type="button" className="em-match" onClick={() => pickClient(c.id)}>
                    <span className="cl-avatar" aria-hidden="true">{(c.nome || c.email)[0].toUpperCase()}</span>
                    <span className="bk-main"><b>{c.nome || 'Por completar'}</b>
                      <span className="sub">{c.email}{c.children.length > 0 && ` · ${c.children.map((k) => k.nome).join(', ')}`}</span></span>
                  </button></li>
                ))}
                {matches.length === 0 && <li className="sub">Nenhum cliente encontrado.</li>}
              </ul>
            )}
            <button type="button" className="link em-new" onClick={() => setManual(true)}>Cliente novo: preencher os dados à mão</button>
          </div>
        )}
        {client && (
          <div className="em-who">
            <div className="em-parent">
              <span className="cl-avatar" aria-hidden="true">{(client.nome || client.email)[0].toUpperCase()}</span>
              <span className="bk-main">
                <span className="fld-label">Responsável</span>
                <b>{client.nome || <em className="muted">Por completar</em>}</b>
                <span className="sub">{client.email}{client.contacto && ` · ${client.contacto}`}</span>
              </span>
              {create && !givenClient && !linkUrl && (
                <button type="button" className="link" onClick={() => { setClient(null); setChildIds([]); setForm((f) => ({ ...f, nome: '', email: '', contacto: '', idade: '', sujeito: '' })); }}>Trocar</button>
              )}
            </div>
            <fieldset className="kid-pick">
              <legend className="fld-label">Consulta para</legend>
              <label className={`chip-check${!isBaby ? ' on' : ''}`}>
                <input type="radio" name="em-patient" checked={!isBaby} onChange={() => choosePatient([], true)} />
                {client.nome || 'Responsável'} <span className="sub">adulto</span>
              </label>
              {kids.map((k) => (
                <label key={k.id} className={`chip-check${isBaby && childIds.includes(k.id) ? ' on' : ''}`}>
                  <input type="checkbox" checked={isBaby && childIds.includes(k.id)} onChange={() => toggleKid(k.id)} />
                  {k.nome}{k.idade_meses != null && <span className="sub">{k.idade_meses} meses</span>}
                </label>
              ))}
            </fieldset>
            {kids.length > 0 && <p className="sub em-hint">Até 2 crianças (irmãos/gémeos) por consulta.</p>}
          </div>
        )}
        <div className="modal-grid">
          {/* From a profile the parent's details come from it; only what it lacks is asked. */}
          {(!create ? FIELDS.slice(0, 3) : manual ? FIELDS.slice(0, 3)
            : client ? FIELDS.slice(0, 3).filter(([k]) => k !== 'email' && !client[k]) : []).map(([k, label]) => (
            <div className="fld" key={k}><label htmlFor={`em-${k}`}>{!client ? (babyManual && k === 'nome' ? 'Nome do responsável' : label) : create ? `${label} do responsável` : `${label} (na marcação)`}</label>
              <input id={`em-${k}`} type={k === 'email' ? 'email' : 'text'} value={form[k] ?? ''} onChange={set(k)} /></div>
          ))}
          {(!create || manual || client) && <>
          {!client && (
            <div className="fld"><label htmlFor="em-sujeito">Sujeito</label>
              <select id="em-sujeito" value={currentSujeito} onChange={set('sujeito')}>
                <option value="">Selecione…</option>
                {unlistedSujeito && <option value={unlistedSujeito}>{unlistedSujeito}</option>}
                {SUJEITO_OPTIONS.map(([v, l]) => <option key={v} value={v}>{l}</option>)}
              </select></div>
          )}
          {babyManual && (
            <fieldset className="em-kids">
              <legend className="fld-label">Bebé{newKids.length > 1 ? 's (gémeos/irmãos)' : ''}: o perfil é criado com a marcação</legend>
              {newKids.map((k, i) => (
                <div className="em-kid" key={i}>
                  <div className="fld"><label htmlFor={`em-kid-nome-${i}`}>Nome do bebé</label>
                    <input id={`em-kid-nome-${i}`} value={k.nome}
                           onChange={(e) => changeKids(newKids.map((x, j) => (j === i ? { ...x, nome: e.target.value } : x)))} /></div>
                  <div className="fld"><label htmlFor={`em-kid-dn-${i}`}>Data de nascimento</label>
                    <input id={`em-kid-dn-${i}`} type="date" max={practiceToday()} value={k.data_nascimento}
                           onChange={(e) => changeKids(newKids.map((x, j) => (j === i ? { ...x, data_nascimento: e.target.value } : x)))} /></div>
                  {newKids.length > 1 && (
                    <button type="button" className="ic" aria-label={`Remover ${k.nome || 'bebé'}`}
                            onClick={() => changeKids(newKids.filter((_, j) => j !== i))}><Trash2 size={15} /></button>
                  )}
                </div>
              ))}
              {newKids.length < 2 && (
                <button type="button" className="link" onClick={() => changeKids([...newKids, { nome: '', data_nascimento: '' }])}>
                  + Adicionar irmão/irmã (gémeos)
                </button>
              )}
            </fieldset>
          )}
          {/* A new baby's age comes from the birth date. */}
          {!babyManual && (
          <div className="fld"><label htmlFor="em-idade">Idade</label>
            <input id="em-idade" value={form.idade ?? ''} onChange={set('idade')} placeholder={isBaby ? 'ex.: 6 meses' : 'ex.: 32 anos'} /></div>
          )}
          <div className="fld"><label htmlFor="em-tipo_consulta">Tipo de consulta</label>
            <select id="em-tipo_consulta" value={currentType} onChange={set('tipo_consulta')}>
              <option value="">Selecione…</option>
              {unlistedType && <option value={unlistedType}>{unlistedType}</option>}
              {CONSULTATION_TYPE_GROUPS.map((g) => (
                <optgroup key={g.label} label={g.label}>
                  {g.options.map((t) => <option key={t.id} value={t.id}>{t.label}</option>)}
                </optgroup>
              ))}
            </select></div>
          <div className="fld"><label htmlFor="em-first">Primeira / Seguimento</label>
            <select id="em-first" value={form.is_first} onChange={set('is_first')}>
              <option value="">Não registado</option>
              <option value="true">Primeira consulta</option>
              <option value="false">Consulta de seguimento</option>
            </select></div>
          <div className="fld"><label htmlFor="em-regime">Regime</label>
            <select id="em-regime" value={form.regime} onChange={set('regime')}>
              <option value="presencial">Presencial</option><option value="online">Online</option>
            </select></div>
          {form.regime === 'presencial' && (
            <div className="fld"><label htmlFor="em-local">Local</label>
              {otherLocal ? (
                <input id="em-local" value={form.local_consulta ?? ''} onChange={set('local_consulta')} placeholder="Nome do local" />
              ) : (
                <select id="em-local" value={form.local_consulta ?? ''}
                        onChange={(e) => (e.target.value === OTHER_LOCAL ? (setOtherLocal(true), setForm((f) => ({ ...f, local_consulta: '' }))) : set('local_consulta')(e))}>
                  <option value="">Selecione…</option>
                  {localOptions.map((l) => <option key={l} value={l}>{l}</option>)}
                  <option value={OTHER_LOCAL}>Outro local…</option>
                </select>
              )}</div>
          )}
          <div className="fld"><label htmlFor="em-slot_date">Data</label>
            <input id="em-slot_date" type="date" value={form.slot_date ?? ''} onChange={set('slot_date')} /></div>
          <div className="fld"><label htmlFor="em-slot_time">Hora</label>
            <input id="em-slot_time" type="time" value={form.slot_time ?? ''} onChange={set('slot_time')} /></div>
          <div className="fld"><label htmlFor="em-duration">Duração</label>
            <select id="em-duration" value={form.duration_minutes} onChange={set('duration_minutes')}>
              <option value={45}>45m</option><option value={60}>1h</option><option value={90}>1h30</option>
            </select></div>
          <div className="fld"><label htmlFor="em-price">Preço (€)</label>
            <input id="em-price" type="number" value={form.price ?? ''} onChange={set('price')} /></div>
          {!withLink && <div className="fld"><label htmlFor="em-status">Estado</label>
            <select id="em-status" value={form.status} onChange={set('status')}>
              {/* Only a booking already awaiting payment can keep that status: it needs a payment link. */}
              {booking?.status === 'aguarda_pagamento' && <option value="aguarda_pagamento">A aguardar pagamento</option>}
              <option value="pendente">Pendente</option><option value="confirmado">Confirmado</option><option value="revisao">Necessita Alteração</option><option value="cancelado">Cancelado</option>
            </select></div>}
          </>}
        </div>
        {!create && booking.contexto && (
          <div className="fld" style={{ marginTop: 14 }}><label htmlFor="em-contexto">Contexto (indicado pelo cliente)</label>
            <textarea id="em-contexto" readOnly rows={4} value={booking.contexto} /></div>
        )}
        {meetLink && (
          <p className="modal-note"><strong>Google Meet:</strong>{' '}
            <a href={meetLink} target="_blank" rel="noopener noreferrer">{meetLink}</a></p>
        )}
        {create && !findClient && form.regime === 'online' && (
          <label htmlFor="em-paylink" className={`modal-option${payLink ? ' on' : ''}`}>
            <input id="em-paylink" type="checkbox" checked={payLink} onChange={(e) => setPayLink(e.target.checked)} disabled={busy || !!linkUrl} />
            <strong>Criar link de pagamento</strong>
            <span className="sub">A consulta só fica confirmada após o pagamento. O link não expira: o cliente pode pagar até 48h antes da consulta (com pelo menos 24h para pagar) e recebe um lembrete 72h antes. Se não pagar a tempo, a marcação é cancelada e o horário libertado.</span>
          </label>
        )}
        {findClient ? null : presencial ? (
          <p className="modal-note">Pagamento presencial (não registado na app). O cliente não recebe emails: contacte-o diretamente.</p>
        ) : booking?.payment_status === 'paid' ? (
          <p className="modal-note"><strong>Pago via Stripe.</strong></p>
        ) : !withLink && (
          <label htmlFor="em-paid" className={`modal-option${form.paid_manually ? ' on' : ''}`}>
            <input id="em-paid" type="checkbox" checked={!!form.paid_manually} onChange={(e) => setForm((f) => ({ ...f, paid_manually: e.target.checked }))} disabled={busy} />
            <strong>Pago (fora da app)</strong>
            <span className="sub">Marque se o cliente já pagou por outra via, por exemplo antes dos pagamentos online.</span>
          </label>
        )}
        {booking?.payment_status === 'authorized' && (
          <p className="modal-note">Pagamento cativo: ao guardar como <strong>Confirmado</strong>, o valor é cobrado ao cliente.</p>
        )}
        {unpaidLink && (
          <div className="modal-option paylink">
            <strong>Link de pagamento</strong>
            <span className="sub">
              Prazo: {fmtPracticeDateTime(linkBooking.pay_deadline)} (hora dos Açores).
              {linkBooking.pay_clicked_at && ` O cliente clicou em pagar a ${fmtPracticeDateTime(linkBooking.pay_clicked_at)}.`}
            </span>
            {reissued ? (
              <>
                <span className="sub"><strong>Novo link gerado: o link anterior deixou de funcionar.</strong> O prazo de pagamento mantém-se.</span>
                <input aria-label="Novo link de pagamento" readOnly value={reissued} style={{ width: '100%' }} onFocus={(e) => e.target.select()} />
                <div className="modal-actions">
                  <button type="button" className="btn-ghost btn-tone t-link" onClick={() => copy(reissued)}>{copied ? 'Copiado ✓' : 'Copiar link'}</button>
                  <button type="button" className="btn-ghost btn-tone t-wa" onClick={() => openWhatsApp(reissued)}>WhatsApp</button>
                  <button type="button" className="btn-ghost btn-tone t-mail" onClick={emailLink} disabled={linkBusy}>Enviar por email</button>
                </div>
              </>
            ) : (
              <>
                <span className="sub">Se o link não estiver a funcionar, gere um novo: o link anterior deixa de funcionar e o prazo de pagamento mantém-se.</span>
                <div className="modal-actions">
                  <button type="button" className="btn-ghost btn-tone t-warn" onClick={reissue} disabled={linkBusy}>{linkBusy ? 'A gerar…' : 'Gerar novo link'}</button>
                </div>
              </>
            )}
            {linkMsg && <span className="sub" role="status">{linkMsg}</span>}
          </div>
        )}
        </div>
        <div className="modal-foot">
        {err && <p className="modal-err" role="alert">{err}</p>}
        {findClient ? (
          <div className="modal-actions">
            <button className="btn-ghost btn-tone t-neutral" onClick={onClose}>Cancelar</button>
          </div>
        ) : linkUrl ? (
          <>
            <p className="modal-note">Marcação criada, a aguardar pagamento. Envie este link ao cliente (pode pagar até {fmtPracticeDateTime(linkBooking.pay_deadline)}):</p>
            <input aria-label="Link de pagamento" readOnly value={linkUrl} style={{ width: '100%' }} onFocus={(e) => e.target.select()} />
            <div className="modal-actions">
              <button className="btn-ghost btn-tone t-link" onClick={() => copy(linkUrl)}>{copied ? 'Copiado ✓' : 'Copiar link'}</button>
              <button className="btn-ghost btn-tone t-wa" onClick={() => openWhatsApp(linkUrl)}>WhatsApp</button>
              <button className="btn-red" onClick={onSaved}>Fechar</button>
            </div>
          </>
        ) : !askSend ? (
          <>
            <p className="modal-note">
              {withLink
                ? 'O horário fica reservado e o evento no Google Calendar é criado quando o cliente pagar.'
                : create
                ? 'A marcação é criada sem verificar a disponibilidade do horário, e é refletida automaticamente no Google Calendar.'
                : 'Ao guardar, a alteração é refletida automaticamente no Google Calendar.'}
            </p>
            <div className="modal-actions">
              <button className="btn-ghost btn-tone t-neutral" onClick={onClose}>Cancelar</button>
              {!create && booking.refundable > 0 && onRefund && (
                <button className="btn-ghost btn-tone t-refund" onClick={onRefund} disabled={busy}>Reembolsar</button>
              )}
              {/* Presencial clients get no emails, so there is nothing to ask. */}
              <button className="btn-red" onClick={() => (presencial ? save(false) : setAskSend(true))} disabled={busy}>
                {busy ? 'A guardar…' : create ? 'Criar' : 'Guardar'}</button>
            </div>
          </>
        ) : (
          <>
            <p className="modal-note">
              {withLink
                ? 'Enviar também o link de pagamento por email ao cliente?'
                : create
                ? 'Enviar um email ao cliente com os detalhes da marcação?'
                : 'Enviar um email ao cliente com os novos detalhes da marcação?'}
            </p>
            <div className="modal-actions">
              <button className="btn-ghost btn-tone t-neutral" onClick={() => setAskSend(false)} disabled={busy}>Voltar</button>
              <button className="btn-ghost btn-tone t-neutral" onClick={() => save(false)} disabled={busy}>{busy ? 'A guardar…' : (create ? 'Criar sem email' : 'Guardar sem email')}</button>
              <button className="btn-red" onClick={() => save(true)} disabled={busy}>{busy ? 'A guardar…' : 'Sim, enviar email'}</button>
            </div>
          </>
        )}
        </div>
    </ModalFrame>
  );
}
