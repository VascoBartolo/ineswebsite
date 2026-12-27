import { useState, useEffect, useRef, useCallback } from 'react';
import { Link } from 'react-router-dom';
import { motion, AnimatePresence } from 'framer-motion';
import { ArrowLeft, Clock, Euro, MapPin, Monitor, User, CheckCircle } from 'lucide-react';
import './BookingPage.css';
import SkipLink from '../components/SkipLink';
import { usePageTitle } from '../hooks/usePageTitle';
import { ENTITY, CANCELLATION_NOTICE_HOURS } from './legalInfo';
import { TermsBody } from './TermsConditions';
import './LegalPage.css';
import { CONSULTATION_TYPES, CLINICS } from '../constants/booking';
import {
  PRACTICE_TZ, practiceOffset, localMinusPractice, fmtUtcOffset, fmtOffsetDiff, shiftTime, slotInstant,
} from '../utils/practiceTime';

// ---- Constants ----

// Clinics closed on Saturdays. The backend is the authority (it returns no
// Saturday slots for these); this only keeps the stated opening hours honest.
const NO_SATURDAY_CLINICS = ['Centro de Psicologia Flávia Bessa (Angra do Heroísmo)'];

// Mirrors compute_price in backend/app.py: two siblings in one consultation cost 10€ more.
function getPrice(isFirst, regime, nKids = 1) {
  if (!regime) return null;
  const extra = nKids === 2 ? 10 : 0;
  if (regime.toLowerCase() === 'presencial') return (isFirst ? 55 : 50) + extra;
  return 50 + extra; // online: the same for first and follow-up
}

const emptyChild = { nome: '', dataNascimento: '' };
const todayIso = () => new Date().toLocaleDateString('sv-SE');

function getDuration(sujeito, isFirst) {
  return isFirst ? 60 : 45;
}

function fmtDuration(min) {
  const h = Math.floor(min / 60), m = min % 60;
  return h && m ? `${h}h${m}m` : h ? `${h}h` : `${m}m`;
}

const MONTH_NAMES = ['Janeiro','Fevereiro','Março','Abril','Maio','Junho','Julho','Agosto','Setembro','Outubro','Novembro','Dezembro'];
const DAY_NAMES_SHORT = ['Dom','Seg','Ter','Qua','Qui','Sex','Sáb'];
const WEEKDAY_NAMES = ['Domingo','Segunda-feira','Terça-feira','Quarta-feira','Quinta-feira','Sexta-feira','Sábado'];

function fmtDate(dateStr) {
  if (!dateStr) return '';
  const d = new Date(dateStr + 'T12:00:00');
  return `${WEEKDAY_NAMES[d.getDay()]}, ${d.getDate()} de ${MONTH_NAMES[d.getMonth()].toLowerCase()} de ${d.getFullYear()}`;
}

// Status shown to the client, straight from the booking lifecycle:
// pendente (awaiting approval) / confirmado / revisao (needs a new time) / cancelado.
function bookingStatusInfo(b) {
  if (!b) return { label: '', cls: '' };
  switch (b.status) {
    case 'confirmado': return { label: 'Confirmado', cls: 'confirmado' };
    case 'revisao':    return { label: 'Necessita Alteração', cls: 'revisao' };
    case 'cancelado':  return { label: 'Cancelado', cls: 'cancelado' };
    case 'aguarda_pagamento': return { label: 'A aguardar pagamento', cls: 'pendente' };
    default:           return { label: 'Pendente', cls: 'pendente' };
  }
}

function paymentLabel(b) {
  const refunded = b.amount_refunded ? ` · reembolsado ${b.amount_refunded}€` : '';
  switch (b.payment_status) {
    case 'authorized': return 'Cativo — cobrado apenas na confirmação';
    case 'paid':       return `Pago${refunded}`;
    case 'refunded':   return `Reembolsado (${b.amount_refunded}€)`;
    case 'released':   return 'Cativação anulada — nada cobrado';
    default:           return null;
  }
}

// What cancelling now does to the client's money (Terms §8).
function cancelPaymentNote(b) {
  if (b.payment_status === 'authorized') return 'A cativação será anulada; não será cobrado qualquer valor.';
  if (b.payment_status !== 'paid') return null;
  const hoursLeft = (slotInstant(b.slot_date, b.slot_time) - new Date()) / 3600000;
  if (hoursLeft < CANCELLATION_NOTICE_HOURS) {
    return `Faltam menos de ${CANCELLATION_NOTICE_HOURS} horas para a consulta: este cancelamento não dá direito a reembolso.`;
  }
  return `O valor de ${b.amount_paid - b.amount_refunded}€ será reembolsado.`;
}

// ---- Calendar Component ----

// Local calendar date as YYYY-MM-DD. Deliberately not toISOString(), which
// converts to UTC and can shift the date by a day in non-UTC timezones.
const toISO = d =>
  `${d.getFullYear()}-${String(d.getMonth() + 1).padStart(2, '0')}-${String(d.getDate()).padStart(2, '0')}`;

function CalendarPicker({ selectedDate, onSelect, duration, regime, localConsulta }) {
  const today = new Date();
  today.setHours(0, 0, 0, 0);

  const [viewYear, setViewYear] = useState(today.getFullYear());
  const [viewMonth, setViewMonth] = useState(today.getMonth());
  const [monthSlots, setMonthSlots] = useState(null); // null until loaded
  const [loadingMonth, setLoadingMonth] = useState(false);

  // One batched request per month/criteria — the backend does a single calendar
  // fetch + single DB query, so the whole month costs one round trip.
  useEffect(() => {
    let cancelled = false;
    (async () => {
      setLoadingMonth(true);
      try {
        const params = new URLSearchParams({
          year: String(viewYear),
          month: String(viewMonth + 1),
          duration: String(duration || 60),
        });
        if (regime) params.set('regime', regime);
        if (localConsulta) params.set('local_consulta', localConsulta);
        const res = await fetch(`/api/availability/month?${params}`);
        const data = await res.json();
        if (!cancelled) setMonthSlots(data.days || {});
      } catch {
        if (!cancelled) setMonthSlots({});
      } finally {
        if (!cancelled) setLoadingMonth(false);
      }
    })();
    return () => { cancelled = true; };
  }, [viewYear, viewMonth, duration, regime, localConsulta]);

  const prevMonth = () => {
    if (viewMonth === 0) { setViewMonth(11); setViewYear(y => y - 1); }
    else setViewMonth(m => m - 1);
  };
  const nextMonth = () => {
    if (viewMonth === 11) { setViewMonth(0); setViewYear(y => y + 1); }
    else setViewMonth(m => m + 1);
  };

  const firstDay = new Date(viewYear, viewMonth, 1);
  const daysInMonth = new Date(viewYear, viewMonth + 1, 0).getDate();
  const startOffset = firstDay.getDay();

  const cells = [];
  for (let i = 0; i < startOffset; i++) cells.push(null);
  for (let d = 1; d <= daysInMonth; d++) cells.push(new Date(viewYear, viewMonth, d));

  const isPast = d => d < today;
  const isSel = d => selectedDate && toISO(d) === selectedDate;
  const isTdy = d => d.getTime() === today.getTime();
  // null while loading; otherwise the real free-slot count for that day.
  const slotsFor = d => (monthSlots ? monthSlots[toISO(d)] ?? 0 : null);

  const canGoPrev = () => {
    const cur = new Date(viewYear, viewMonth, 1);
    const now = new Date(today.getFullYear(), today.getMonth(), 1);
    return cur > now;
  };

  return (
    <div className="cal-picker">
      <div className="cal-header">
        <button className="cal-nav" onClick={prevMonth} type="button" disabled={!canGoPrev()} aria-label="Mês anterior">‹</button>
        <span className="cal-month-label" aria-live="polite">{MONTH_NAMES[viewMonth]} {viewYear}</span>
        <button className="cal-nav" onClick={nextMonth} type="button" aria-label="Mês seguinte">›</button>
      </div>
      <div className="cal-grid">
        {DAY_NAMES_SHORT.map(d => <div key={d} className="cal-day-header" aria-hidden="true">{d}</div>)}
        {cells.map((d, i) => {
          if (!d) return <div key={`empty-${i}`} className="cal-cell cal-empty" aria-hidden="true" />;
          const iso = toISO(d);
          const count = slotsFor(d);
          const available = !isPast(d) && count > 0;
          const vagas = count === null ? 'a carregar' : available ? `${count} ${count === 1 ? 'vaga' : 'vagas'}` : 'sem vagas';
          return (
            <button
              type="button"
              key={iso}
              className={[
                'cal-cell',
                available ? 'cal-available' : 'cal-disabled',
                isSel(d) ? 'cal-selected' : '',
                isTdy(d) && !isSel(d) ? 'cal-today' : '',
              ].join(' ').trim()}
              disabled={!available}
              aria-pressed={!!isSel(d)}
              aria-label={`${WEEKDAY_NAMES[d.getDay()]}, ${d.getDate()} de ${MONTH_NAMES[d.getMonth()].toLowerCase()}, ${vagas}`}
              onClick={() => onSelect(iso)}
            >
              {d.getDate()}
              {available && <span className="cal-slots" aria-hidden="true">{count}</span>}
            </button>
          );
        })}
      </div>
      <div className="cal-legend">
        {loadingMonth
          ? 'A carregar disponibilidade…'
          : 'O número em cada dia indica as vagas disponíveis.'}
      </div>
    </div>
  );
}

// ---- Time zone note ----

// Slots are practice time. Say so, name the zone and this date's offset, and
// translate for visitors elsewhere (mainland clients booking online are an hour ahead).
function TimezoneNote({ dateStr }) {
  const diff = localMinusPractice(dateStr);
  return (
    <div className="tz-note" role="note">
      <Clock size={16} aria-hidden="true" />
      <p>
        <strong>Todos os horários estão na hora dos Açores</strong>{' '}
        ({PRACTICE_TZ}): {fmtUtcOffset(practiceOffset(dateStr))} {dateStr ? 'nesta data' : 'hoje'}.
        Os Açores estão em UTC−1 no inverno e UTC+0 no verão.
        {diff !== 0 && (
          <span className="tz-note-local">
            {' '}A sua hora local está {fmtOffsetDiff(diff)} {diff > 0 ? 'à frente' : 'atrás'}:
            {' '}16:30 nos Açores são {shiftTime('16:30', diff)} para si.
          </span>
        )}
      </p>
    </div>
  );
}

// ---- Step Indicator ----

const STEP_LABELS = ['Consulta', 'Regime', 'Data & Hora', 'Dados Pessoais'];

function StepIndicator({ current, total }) {
  return (
    <div className="step-indicator">
      {Array.from({ length: total }, (_, i) => i + 1).map(s => (
        <div key={s} className="step-item">
          <div className={`step-circle ${s < current ? 'done' : ''} ${s === current ? 'active' : ''}`}>
            {s < current ? <CheckCircle size={16} /> : s}
          </div>
          <span className={`step-label ${s === current ? 'active' : ''}`}>{STEP_LABELS[s - 1]}</span>
          {s < total && <div className={`step-line ${s < current ? 'done' : ''}`} />}
        </div>
      ))}
    </div>
  );
}

// Children only count for a baby consultation.
const nKids = form => (form.sujeito === 'bebé' ? form.criancas.length : 1);

// ---- Booking Summary Bar ----

function SummaryBar({ form }) {
  const isFirst = form.primeiraConsulta === 'primeira';
  const price = getPrice(isFirst, form.regime, nKids(form));
  const duration = getDuration(form.sujeito, isFirst);
  const localLabel = form.regime === 'presencial' ? form.localConsulta : 'Online';
  return (
    <div className="summary-bar">
      <span className="summary-item">{form.tipoConsulta}</span>
      {localLabel && <><span className="summary-sep">·</span><span className="summary-item">{localLabel}</span></>}
      {form.slotDate && (
        <><span className="summary-sep">·</span><span className="summary-item">{fmtDate(form.slotDate)}{form.slotTime ? ` às ${form.slotTime} (hora dos Açores)` : ''}</span></>
      )}
      {price && <span className="summary-price">{price}€ · {fmtDuration(duration)}</span>}
    </div>
  );
}

// ---- Main Component ----

const TOTAL_STEPS = 4;

const emptyForm = {
  sujeito: '',
  tipoConsulta: '',
  primeiraConsulta: '', // 'primeira' | 'seguimento'
  regime: '',
  localConsulta: '',
  slotDate: '',
  slotTime: '',
  nome: '',
  idade: '',
  criancas: [emptyChild],
  email: '',
  contacto: '',
  contexto: '',
  termsRead: false,
  termsAccepted: false,
};

// Deep-link from emails: /marcar-consulta?tab=verificar&ref=IB-XXXX lands the client
// on the lookup tab with the reference pre-filled. The email is intentionally NOT
// carried in the URL (privacy: it would leak into history/logs/referrers) — the
// client still enters it, which keeps a light verification step.
// Stripe Checkout returns to ?pagamento=ok|cancelado&ref=IB-XXXX.
function readDeepLink() {
  const params = new URLSearchParams(window.location.search);
  const ref = (params.get('ref') || '').toUpperCase();
  const payment = params.get('pagamento') || '';
  return { ref, payment, verify: !payment && (params.get('tab') === 'verificar' || !!ref) };
}

export default function BookingPage() {
  usePageTitle('Marcar Consulta');
  const [deepLink] = useState(readDeepLink);
  const [activeTab, setActiveTab] = useState(deepLink.verify ? 'verificar' : 'nova');

  // Booking form state
  const [step, setStep] = useState(1);
  const [form, setForm] = useState(emptyForm);
  const [slots, setSlots] = useState({ key: null, list: [] });
  const [slotsReload, setSlotsReload] = useState(0);
  const [submitting, setSubmitting] = useState(false);
  const [confirmedBooking, setConfirmedBooking] = useState(null);
  const [formError, setFormError] = useState(deepLink.payment === 'cancelado'
    ? 'O pagamento foi cancelado e a marcação não foi feita. Pode escolher novamente o horário.' : '');
  const [paidRef, setPaidRef] = useState(['ok', 'confirmado'].includes(deepLink.payment) ? deepLink.ref : '');

  // Back from Checkout without paying: release the held slot now, not when the hold lapses.
  useEffect(() => {
    if (deepLink.payment === 'cancelado' && deepLink.ref) {
      fetch(`/api/payments/${encodeURIComponent(deepLink.ref)}/abandon`, { method: 'POST' }).catch(() => {});
    }
  }, [deepLink]);
  // Set when the client moves between steps, so the new step's heading takes
  // focus and screen readers announce where they are.
  const focusStepTitle = useRef(false);
  const stepTitleRef = useCallback(el => {
    if (el && focusStepTitle.current) {
      focusStepTitle.current = false;
      el.focus();
    }
  }, []);
  const goToStep = next => {
    setFormError('');
    focusStepTitle.current = true;
    setStep(next);
  };

  // Lookup state
  const [lookupRef, setLookupRef] = useState(deepLink.ref);
  const [lookupEmail, setLookupEmail] = useState('');
  const [lookupResult, setLookupResult] = useState(null);
  const [lookupError, setLookupError] = useState('');
  const [lookupLoading, setLookupLoading] = useState(false);
  const [cancelConfirm, setCancelConfirm] = useState(false);
  const [cancelLoading, setCancelLoading] = useState(false);
  const [editMode, setEditMode] = useState(false);
  const [editMessage, setEditMessage] = useState('');
  const [editLoading, setEditLoading] = useState(false);
  const [editSent, setEditSent] = useState(false);

  const isFirst = form.primeiraConsulta === 'primeira';
  const duration = getDuration(form.sujeito, isFirst);
  const consultTypes = form.sujeito ? CONSULTATION_TYPES[form.sujeito] : [];

  // Free times for the chosen date and criteria. Keyed on the query so that when
  // the client clicks through dates quickly, only the latest answer is shown —
  // the superseded request is aborted and can never land under the wrong date.
  const slotQuery = form.slotDate && form.primeiraConsulta && form.regime
    ? new URLSearchParams({
      date: form.slotDate,
      duration: String(duration),
      regime: form.regime,
      ...(form.localConsulta ? { local_consulta: form.localConsulta } : {}),
    }).toString()
    : null;
  const slotsKey = slotQuery && `${slotQuery}#${slotsReload}`;

  useEffect(() => {
    if (!slotsKey) return undefined;
    const ctrl = new AbortController();
    fetch(`/api/availability?${slotQuery}`, { signal: ctrl.signal })
      .then(res => res.json())
      .then(data => setSlots({ key: slotsKey, list: data.slots || [] }))
      .catch(e => { if (e.name !== 'AbortError') setSlots({ key: slotsKey, list: [] }); });
    return () => ctrl.abort();
  }, [slotQuery, slotsKey]);

  const loadingSlots = !!slotsKey && slots.key !== slotsKey;
  const availableSlots = slotsKey && slots.key === slotsKey ? slots.list : [];
  // A time picked earlier only counts while it is still offered for the current criteria.
  const slotChosen = !!form.slotTime && availableSlots.includes(form.slotTime);
  const localDiff = form.slotDate ? localMinusPractice(form.slotDate) : 0;
  const lookupIsPast = !!lookupResult && slotInstant(lookupResult.slot_date, lookupResult.slot_time) < new Date();

  function canProceed() {
    if (step === 1) return !!(form.sujeito && form.tipoConsulta && form.primeiraConsulta);
    if (step === 2) return !!(form.regime && (form.regime === 'online' || form.localConsulta));
    if (step === 3) return !!form.slotDate && slotChosen;
    const aboutWho = isBaby ? form.criancas.every(c => c.nome.trim() && c.dataNascimento) : !!form.idade.trim();
    if (step === 4) return !!(form.nome && aboutWho && form.email && form.contacto && form.termsAccepted);
    return false;
  }

  const isOnline = form.regime === 'online';
  const isBaby = form.sujeito === 'bebé';
  const kids = nKids(form);
  const priceNow = getPrice(isFirst, form.regime, kids);

  function setChild(i, key, value) {
    setForm(prev => ({ ...prev, criancas: prev.criancas.map((c, j) => (j === i ? { ...c, [key]: value } : c)) }));
  }

  function setField(key, value) {
    setForm(prev => ({ ...prev, [key]: value }));
  }

  async function handleSubmit() {
    setSubmitting(true);
    setFormError('');
    try {
      // Online consultations are paid up front on Stripe's hosted Checkout.
      const res = await fetch(isOnline ? '/api/payments/checkout' : '/api/bookings', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({
          terms_accepted: form.termsAccepted,
          sujeito: form.sujeito,
          tipo_consulta: form.tipoConsulta,
          is_first: form.primeiraConsulta === 'primeira',
          regime: form.regime,
          local_consulta: form.localConsulta || undefined,
          slot_date: form.slotDate,
          slot_time: form.slotTime,
          nome: form.nome,
          ...(isBaby
            ? { criancas: form.criancas.map(c => ({ nome: c.nome.trim(), data_nascimento: c.dataNascimento })) }
            : { idade: form.idade.trim() }),
          email: form.email,
          contacto: form.contacto,
          contexto: form.contexto || undefined,
        }),
      });
      const data = await res.json();
      if (!res.ok) {
        if (data.error === 'slot_unavailable') {
          goToStep(3);
          setFormError('Este horário já não está disponível. Por favor escolha outro.');
          setField('slotTime', '');
          setSlotsReload(n => n + 1);
        } else {
          setFormError(data.message || 'Erro ao processar a marcação. Tente novamente.');
        }
      } else if (data.url) {
        // Stays "A processar..." while the browser leaves for Stripe.
        window.location.assign(data.url);
        return;
      } else {
        setConfirmedBooking(data.booking);
      }
    } catch {
      setFormError('Erro de ligação. Verifique a sua conexão e tente novamente.');
    }
    setSubmitting(false);
  }

  async function handleLookup(e) {
    e.preventDefault();
    setLookupError('');
    setLookupResult(null);
    setLookupLoading(true);
    setCancelConfirm(false);
    setEditMode(false);
    setEditSent(false);
    try {
      // In the body, not the URL: a query string holding the email would land in
      // server access logs and browser history.
      const res = await fetch('/api/bookings/lookup', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ reference: lookupRef, email: lookupEmail }),
      });
      const data = await res.json();
      if (!res.ok) {
        setLookupError('Marcação não encontrada. Verifique a referência e o email.');
      } else {
        setLookupResult(data.booking);
      }
    } catch {
      setLookupError('Erro de ligação. Tente novamente.');
    } finally {
      setLookupLoading(false);
    }
  }

  async function handleCancel() {
    setCancelLoading(true);
    try {
      const res = await fetch(`/api/bookings/${lookupResult.reference}/cancel`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: lookupEmail }),
      });
      const data = await res.json();
      if (res.ok) {
        setLookupResult(data.booking);
        setCancelConfirm(false);
      } else {
        setLookupError(data.message || 'Erro ao cancelar.');
      }
    } catch {
      setLookupError('Erro de ligação.');
    } finally {
      setCancelLoading(false);
    }
  }

  async function handleEditRequest(e) {
    e.preventDefault();
    setEditLoading(true);
    try {
      const res = await fetch(`/api/bookings/${lookupResult.reference}/edit-request`, {
        method: 'PUT',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ email: lookupEmail, message: editMessage }),
      });
      if (res.ok) {
        setEditSent(true);
        setEditMode(false);
      } else {
        setLookupError('Erro ao enviar pedido.');
      }
    } catch {
      setLookupError('Erro de ligação.');
    } finally {
      setEditLoading(false);
    }
  }

  // ---- Back from Stripe ----
  // The redirect proves nothing about the payment; the webhook records it and the
  // emails follow, so this only acknowledges the request.

  if (paidRef) {
    return (
      <div className="booking-page">
        <SkipLink />
        <div className="booking-header">
          <div className="booking-header-inner">
            <Link to="/" className="back-link"><ArrowLeft size={16} /> Voltar ao início</Link>
            <img src="/images/vermelho-128.webp" alt="IB Nutrição" className="booking-logo" />
          </div>
        </div>
        <main className="booking-main" id="main" tabIndex={-1}>
        <div className="booking-container">
          <motion.div className="success-screen" initial={{ opacity: 0, scale: 0.95 }} animate={{ opacity: 1, scale: 1 }} transition={{ duration: 0.5 }}>
            <div className="success-check" aria-hidden="true">✓</div>
            {deepLink.payment === 'confirmado' ? (<>
              <h2 className="success-title">Pagamento Recebido</h2>
              <p className="success-subtitle">
                Assim que o pagamento for registado, a consulta fica confirmada e receberá um email com os detalhes.
              </p>
            </>) : (<>
              <h2 className="success-title">Pedido Recebido</h2>
              <p className="success-subtitle">
                Assim que o pagamento for registado, receberá um email com os detalhes. A consulta fica
                confirmada quando a nutricionista a aprovar; com cartão ou PayPal o valor só é cobrado nesse momento.
              </p>
            </>)}
            <div className="success-ref-box">
              <span className="success-ref-label">Referência da consulta</span>
              <span className="success-ref">{paidRef}</span>
            </div>
            <p className="success-note">
              Guarde a referência <strong>{paidRef}</strong> — é necessária para consultar ou alterar a sua marcação.
            </p>
            <div className="success-actions">
              <button className="btn-secondary" onClick={() => { setActiveTab('verificar'); setLookupRef(paidRef); setPaidRef(''); }}>
                Ver estado da marcação
              </button>
              <Link to="/" className="btn-primary">Voltar ao início</Link>
            </div>
          </motion.div>
        </div>
        </main>
      </div>
    );
  }

  // ---- Success Screen ----

  if (confirmedBooking) {
    return (
      <div className="booking-page">
        <SkipLink />
        <div className="booking-header">
          <div className="booking-header-inner">
            <Link to="/" className="back-link"><ArrowLeft size={16} /> Voltar ao início</Link>
            <img src="/images/vermelho-128.webp" alt="IB Nutrição" className="booking-logo" />
          </div>
        </div>
        <main className="booking-main" id="main" tabIndex={-1}>
        <div className="booking-container">
          <motion.div
            className="success-screen"
            initial={{ opacity: 0, scale: 0.95 }}
            animate={{ opacity: 1, scale: 1 }}
            transition={{ duration: 0.5 }}
          >
            <div className="success-check" aria-hidden="true">✓</div>
            <h2 className="success-title">Consulta Marcada!</h2>
            <p className="success-subtitle">
              {confirmedBooking.regime?.toLowerCase() === 'online'
                ? 'Receberá uma confirmação no seu email em breve.'
                : 'Guarde esta referência. A nutricionista irá contactá-lo(a) para confirmar a consulta.'}
            </p>

            <div className="success-ref-box">
              <span className="success-ref-label">Referência da consulta</span>
              <span className="success-ref">{confirmedBooking.reference}</span>
            </div>

            <div className="success-details">
              <div className="success-row"><span>Consulta</span><strong>{confirmedBooking.tipo_consulta}</strong></div>
              <div className="success-row"><span>Regime</span><strong>{confirmedBooking.regime}{confirmedBooking.local_consulta ? ` — ${confirmedBooking.local_consulta}` : ''}</strong></div>
              <div className="success-row"><span>Data</span><strong>{fmtDate(confirmedBooking.slot_date)}</strong></div>
              <div className="success-row"><span>Hora</span><strong>{confirmedBooking.slot_time} (hora dos Açores)</strong></div>
              <div className="success-row"><span>Duração</span><strong>{fmtDuration(confirmedBooking.duration_minutes)}</strong></div>
              <div className="success-row"><span>Preço</span><strong>{confirmedBooking.price}€</strong></div>
            </div>

            <p className="success-note">
              Guarde a referência <strong>{confirmedBooking.reference}</strong> — é necessária para consultar ou alterar a sua marcação.
            </p>

            <div className="success-actions">
              <button
                className="btn-secondary"
                onClick={() => { setActiveTab('verificar'); setConfirmedBooking(null); setLookupRef(confirmedBooking.reference); setLookupEmail(confirmedBooking.email); }}
              >
                Ver detalhes da marcação
              </button>
              <Link to="/" className="btn-primary">Voltar ao início</Link>
            </div>
          </motion.div>
        </div>
        </main>
      </div>
    );
  }

  // ---- Main Page ----

  return (
    <div className="booking-page">
      <SkipLink />
      <div className="booking-header">
        <div className="booking-header-inner">
          <Link to="/" className="back-link"><ArrowLeft size={16} /> Voltar ao início</Link>
          <img src="/images/vermelho-128.webp" alt="IB Nutrição" className="booking-logo" />
        </div>
      </div>

      <main className="booking-main" id="main" tabIndex={-1}>
      <div className="booking-hero">
        <span className="booking-eyebrow">IB Nutrição</span>
        <h1 className="booking-title">Marcar Consulta</h1>
        <p className="booking-subtitle">Consultas na gravidez, introdução alimentar, nutrição pediátrica e muito mais — presencialmente na Ilha Terceira ou online.</p>
      </div>

      <div className="booking-container">
        <div className="booking-tabs" role="tablist" aria-label="Marcações">
          <button type="button" role="tab" id="tab-nova" aria-selected={activeTab === 'nova'} aria-controls="booking-panel"
                  className={`booking-tab ${activeTab === 'nova' ? 'active' : ''}`} onClick={() => setActiveTab('nova')}>
            Nova Marcação
          </button>
          <button type="button" role="tab" id="tab-verificar" aria-selected={activeTab === 'verificar'} aria-controls="booking-panel"
                  className={`booking-tab ${activeTab === 'verificar' ? 'active' : ''}`} onClick={() => setActiveTab('verificar')}>
            Verificar / Cancelar
          </button>
        </div>

        <AnimatePresence mode="wait">
          {activeTab === 'nova' ? (

            // ======= BOOKING FORM =======
            <motion.div key="nova" id="booking-panel" role="tabpanel" aria-labelledby="tab-nova" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
              <StepIndicator current={step} total={TOTAL_STEPS} />

              <AnimatePresence mode="wait">
                <motion.div
                  key={step}
                  initial={{ opacity: 0, x: 24 }}
                  animate={{ opacity: 1, x: 0 }}
                  exit={{ opacity: 0, x: -24 }}
                  transition={{ duration: 0.28 }}
                  className="form-card"
                >

                  {/* ---- STEP 1: Consulta ---- */}
                  {step === 1 && (
                    <>
                      <h2 className="form-step-title" ref={stepTitleRef} tabIndex={-1}>Sobre a Consulta</h2>

                      <div className="form-section">
                        <p className="field-label" id="lbl-sujeito">Para quem é a consulta?</p>
                        <div className="choice-cards" role="group" aria-labelledby="lbl-sujeito">
                          <button
                            type="button"
                            className={`choice-card ${form.sujeito === 'adulto' ? 'selected' : ''}`}
                            aria-pressed={form.sujeito === 'adulto'}
                            onClick={() => { setField('sujeito', 'adulto'); setField('tipoConsulta', ''); }}
                          >
                            <User size={28} strokeWidth={1.5} />
                            <span className="choice-label">Adulto</span>
                          </button>
                          <button
                            type="button"
                            className={`choice-card ${form.sujeito === 'bebé' ? 'selected' : ''}`}
                            aria-pressed={form.sujeito === 'bebé'}
                            onClick={() => { setField('sujeito', 'bebé'); setField('tipoConsulta', ''); }}
                          >
                            <svg aria-hidden="true" width="28" height="28" viewBox="0 0 24 24" fill="none" stroke="currentColor" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round"><circle cx="12" cy="8" r="3"/><path d="M8 14s-3 0-3 3v1h14v-1c0-3-3-3-3-3H8z"/><path d="M9 8c0 0-.5-2 1-3 1-1 3-.5 3-.5"/></svg>
                            <span className="choice-label">Bebé/Criança</span>
                          </button>
                        </div>
                      </div>

                      {form.sujeito && (
                        <motion.div className="form-section" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                          <p className="field-label" id="lbl-tipo">Tipo de consulta</p>
                          <div className="radio-list" role="radiogroup" aria-labelledby="lbl-tipo">
                            {consultTypes.map(t => (
                              <label key={t.id} className={`radio-item ${form.tipoConsulta === t.id ? 'selected' : ''}`}>
                                <input
                                  type="radio"
                                  name="tipoConsulta"
                                  value={t.id}
                                  checked={form.tipoConsulta === t.id}
                                  onChange={() => setForm(prev => ({ ...prev, tipoConsulta: t.id, primeiraConsulta: '' }))}
                                />
                                <span className="radio-label">{t.label}</span>
                              </label>
                            ))}
                          </div>
                        </motion.div>
                      )}

                      {form.tipoConsulta && isBaby && (
                        <motion.div className="form-section" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                          <p className="field-label" id="lbl-kids">Quantas crianças vêm à consulta?</p>
                          <div className="choice-cards" role="group" aria-labelledby="lbl-kids">
                            {[1, 2].map(n => (
                              <button
                                key={n}
                                type="button"
                                className={`choice-card ${kids === n ? 'selected' : ''}`}
                                aria-pressed={kids === n}
                                onClick={() => setForm(prev => ({
                                  ...prev,
                                  criancas: n === 1 ? prev.criancas.slice(0, 1) : [prev.criancas[0], prev.criancas[1] || emptyChild],
                                }))}
                              >
                                <span className="choice-label">{n === 1 ? 'Uma criança' : 'Duas crianças'}</span>
                                <span className="choice-sub">{n === 1 ? 'Consulta individual' : 'Irmãos ou gémeos · +10€'}</span>
                              </button>
                            ))}
                          </div>
                        </motion.div>
                      )}

                      {form.tipoConsulta && (
                        <motion.div className="form-section" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                          <p className="field-label" id="lbl-primeira">É uma primeira consulta ou consulta de seguimento?</p>
                          <div className="choice-cards" role="group" aria-labelledby="lbl-primeira">
                            <button
                              type="button"
                              className={`choice-card ${form.primeiraConsulta === 'primeira' ? 'selected' : ''}`}
                            aria-pressed={form.primeiraConsulta === 'primeira'}
                              onClick={() => setField('primeiraConsulta', 'primeira')}
                            >
                              <span className="choice-label">Primeira Consulta</span>
                              <span className="choice-sub">
                                Presencial {getPrice(true, 'presencial', kids)}€&nbsp;·&nbsp;Online {getPrice(true, 'online', kids)}€&nbsp;·&nbsp;{fmtDuration(getDuration(form.sujeito, true))}
                              </span>
                            </button>
                            <button
                              type="button"
                              className={`choice-card ${form.primeiraConsulta === 'seguimento' ? 'selected' : ''}`}
                            aria-pressed={form.primeiraConsulta === 'seguimento'}
                              onClick={() => setField('primeiraConsulta', 'seguimento')}
                            >
                              <span className="choice-label">Consulta de Seguimento</span>
                              <span className="choice-sub">{getPrice(false, 'presencial', kids)}€&nbsp;·&nbsp;{fmtDuration(getDuration(form.sujeito, false))}</span>
                            </button>
                          </div>
                        </motion.div>
                      )}
                    </>
                  )}

                  {/* ---- STEP 2: Regime ---- */}
                  {step === 2 && (
                    <>
                      <h2 className="form-step-title" ref={stepTitleRef} tabIndex={-1}>Regime & Local</h2>

                      <div className="form-section">
                        <p className="field-label" id="lbl-regime">Modo da consulta</p>
                        <div className="choice-cards" role="group" aria-labelledby="lbl-regime">
                          <button
                            type="button"
                            className={`choice-card ${form.regime === 'presencial' ? 'selected' : ''}`}
                            aria-pressed={form.regime === 'presencial'}
                            onClick={() => { setField('regime', 'presencial'); setField('localConsulta', ''); }}
                          >
                            <MapPin size={28} strokeWidth={1.5} />
                            <span className="choice-label">Presencial</span>
                            <span className="choice-sub">Ilha Terceira, Açores</span>
                          </button>
                          <button
                            type="button"
                            className={`choice-card ${form.regime === 'online' ? 'selected' : ''}`}
                            aria-pressed={form.regime === 'online'}
                            onClick={() => { setField('regime', 'online'); setField('localConsulta', ''); }}
                          >
                            <Monitor size={28} strokeWidth={1.5} />
                            <span className="choice-label">Online</span>
                            <span className="choice-sub">Todo o Portugal</span>
                          </button>
                        </div>
                      </div>

                      {form.regime === 'presencial' && (
                        <motion.div className="form-section" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                          <p className="field-label" id="lbl-clinica">Escolha a clínica</p>
                          <div className="radio-list" role="radiogroup" aria-labelledby="lbl-clinica">
                            {CLINICS.map(c => (
                              <label key={c} className={`radio-item ${form.localConsulta === c ? 'selected' : ''}`}>
                                <input
                                  type="radio"
                                  name="localConsulta"
                                  value={c}
                                  checked={form.localConsulta === c}
                                  onChange={() => setField('localConsulta', c)}
                                />
                                <span className="radio-label">{c}</span>
                              </label>
                            ))}
                          </div>
                        </motion.div>
                      )}

                      {form.regime && (
                        <motion.div className="price-card" initial={{ opacity: 0, y: 10 }} animate={{ opacity: 1, y: 0 }}>
                          <div className="price-card-row">
                            <div className="price-card-item">
                              <Euro size={18} />
                              <span>Preço estimado</span>
                              <strong>{priceNow}€</strong>
                            </div>
                            <div className="price-card-divider" />
                            <div className="price-card-item">
                              <Clock size={18} />
                              <span>Duração</span>
                              <strong>{fmtDuration(getDuration(form.sujeito, isFirst))}</strong>
                            </div>
                          </div>
                          <div className="price-card-note">
                            <span>Presencial: Primeira {getPrice(true, 'presencial', kids)}€ · Seguimento {getPrice(false, 'presencial', kids)}€</span>
                            <span>·</span>
                            <span>Online: sempre {getPrice(true, 'online', kids)}€</span>
                          </div>
                        </motion.div>
                      )}
                    </>
                  )}

                  {/* ---- STEP 3: Date & Time ---- */}
                  {step === 3 && (
                    <>
                      <h2 className="form-step-title" ref={stepTitleRef} tabIndex={-1}>Data & Hora</h2>
                      <p className="form-step-sub">
                        {NO_SATURDAY_CLINICS.includes(form.localConsulta)
                          ? 'Seg–Sex 16h30–20h00 · encerrado ao sábado'
                          : 'Seg–Sex 16h30–20h00 · Sáb 09h00–12h00 e 13h00–14h30'}
                      </p>
                      <TimezoneNote dateStr={form.slotDate} />

                      <div className="date-time-layout">
                        <div className="form-section">
                          <p className="field-label">Escolha uma data</p>
                          <CalendarPicker
                            selectedDate={form.slotDate}
                            onSelect={d => setForm(prev => ({ ...prev, slotDate: d, slotTime: '' }))}
                            duration={duration}
                            regime={form.regime}
                            localConsulta={form.localConsulta}
                          />
                        </div>

                        <div className="form-section slots-section">
                          <p className="field-label">
                            {form.slotDate ? `Horários — ${fmtDate(form.slotDate)}` : 'Selecione uma data para ver os horários'}
                          </p>
                          {!form.slotDate && (
                            <div className="slots-placeholder">
                              <Clock size={32} strokeWidth={1.2} />
                              <span>Escolha uma data à esquerda</span>
                            </div>
                          )}
                          {form.slotDate && loadingSlots && (
                            <div className="slots-loading">A verificar disponibilidade...</div>
                          )}
                          {form.slotDate && !loadingSlots && availableSlots.length === 0 && (
                            <div className="slots-empty">
                              Sem horários disponíveis para esta data.<br />Por favor escolha outro dia.
                            </div>
                          )}
                          {form.slotDate && !loadingSlots && availableSlots.length > 0 && (
                            <div className="slots-grid" role="group" aria-label={`Horários disponíveis, hora dos Açores`}>
                              {availableSlots.map(slot => (
                                <button
                                  key={slot}
                                  type="button"
                                  className={`slot-btn ${form.slotTime === slot ? 'selected' : ''}`}
                                  aria-pressed={form.slotTime === slot}
                                  onClick={() => setField('slotTime', slot)}
                                >
                                  {slot}
                                  {localDiff !== 0 && <span className="slot-local">{shiftTime(slot, localDiff)} para si</span>}
                                </button>
                              ))}
                            </div>
                          )}
                          {form.slotDate && !loadingSlots && (
                            <p className="slots-note">
                              Duração da consulta: <strong>{fmtDuration(duration)}</strong>
                            </p>
                          )}
                        </div>
                      </div>
                    </>
                  )}

                  {/* ---- STEP 4: Personal Details ---- */}
                  {step === 4 && (
                    <>
                      <h2 className="form-step-title" ref={stepTitleRef} tabIndex={-1}>Dados Pessoais</h2>
                      <SummaryBar form={form} />

                      <div className="personal-grid">
                        <div className="p-field">
                          <label htmlFor="bk-nome">{isBaby ? 'O seu nome (mãe, pai ou responsável)' : 'Nome completo'} <span className="req">*</span></label>
                          <input
                            type="text"
                            id="bk-nome"
                            value={form.nome}
                            onChange={e => setField('nome', e.target.value)}
                            placeholder="Nome e apelido"
                            maxLength={200}
                          />
                        </div>
                        {!isBaby && (
                          <div className="p-field">
                            <label htmlFor="bk-idade">Idade (Anos) <span className="req">*</span></label>
                            <input
                              type="text"
                              id="bk-idade"
                              value={form.idade}
                              onChange={e => setField('idade', e.target.value)}
                              placeholder="Ex: 34"
                              maxLength={50}
                            />
                          </div>
                        )}
                        {isBaby && form.criancas.map((c, i) => (
                          <div className="p-field-pair" key={i}>
                            <div className="p-field">
                              <label htmlFor={`bk-kid-nome-${i}`}>
                                {kids === 2 ? `Nome da ${i + 1}.ª criança` : 'Nome do bebé / criança'} <span className="req">*</span>
                              </label>
                              <input
                                type="text"
                                id={`bk-kid-nome-${i}`}
                                value={c.nome}
                                onChange={e => setChild(i, 'nome', e.target.value)}
                                placeholder="Nome e apelido"
                                maxLength={200}
                              />
                            </div>
                            <div className="p-field">
                              <label htmlFor={`bk-kid-nasc-${i}`}>Data de nascimento <span className="req">*</span></label>
                              <input
                                type="date"
                                id={`bk-kid-nasc-${i}`}
                                value={c.dataNascimento}
                                max={todayIso()}
                                onChange={e => setChild(i, 'dataNascimento', e.target.value)}
                              />
                            </div>
                          </div>
                        ))}
                        <div className="p-field">
                          <label htmlFor="bk-email">Email <span className="req">*</span></label>
                          <input
                            type="email"
                            id="bk-email"
                            value={form.email}
                            onChange={e => setField('email', e.target.value)}
                            placeholder="O seu email"
                            maxLength={200}
                          />
                        </div>
                        <div className="p-field">
                          <label htmlFor="bk-contacto">Contacto telefónico <span className="req">*</span></label>
                          <input
                            type="tel"
                            id="bk-contacto"
                            value={form.contacto}
                            onChange={e => setField('contacto', e.target.value)}
                            placeholder="+351 9XX XXX XXX"
                            maxLength={50}
                          />
                        </div>
                        <div className="p-field full-width">
                          <label htmlFor="bk-contexto">Contexto sobre a consulta <span className="optional">(opcional)</span></label>
                          <textarea
                            id="bk-contexto"
                            value={form.contexto}
                            onChange={e => setField('contexto', e.target.value)}
                            placeholder="Descreva brevemente o motivo da consulta, dúvidas ou informações relevantes..."
                            rows={4}
                            maxLength={2000}
                          />
                        </div>
                      </div>

                      {isOnline && (
                        <div className="payment-note">
                          <strong>Pagamento online de {priceNow}€</strong> por cartão, Apple Pay,
                          Google Pay, PayPal ou MB WAY, numa página segura da Stripe. Com cartão ou PayPal o valor
                          fica apenas cativo e só é cobrado quando a nutricionista confirmar a consulta; com MB WAY é
                          cobrado de imediato e reembolsado se a consulta não for confirmada. Cancelamentos com pelo
                          menos {CANCELLATION_NOTICE_HOURS} horas de antecedência são reembolsados na totalidade.
                        </div>
                      )}

                      <div
                        className="terms-scroll legal-content"
                        // Focusable so keyboard users can scroll it.
                        // eslint-disable-next-line jsx-a11y/no-noninteractive-tabindex
                        tabIndex={0}
                        role="region"
                        aria-label="Termos e Condições"
                        onScroll={e => {
                          const el = e.currentTarget;
                          if (!form.termsRead && el.scrollTop + el.clientHeight >= el.scrollHeight - 8) setField('termsRead', true);
                        }}
                      >
                        <TermsBody linkTarget="_blank" />
                      </div>
                      {!form.termsRead && (
                        <p className="terms-scroll-hint">Leia os Termos e Condições até ao fim para poder aceitar.</p>
                      )}

                      <label className={`terms-consent${form.termsRead ? '' : ' is-disabled'}`}>
                        <input
                          type="checkbox"
                          checked={form.termsAccepted}
                          disabled={!form.termsRead}
                          onChange={e => setField('termsAccepted', e.target.checked)}
                        />
                        <span>
                          Li e aceito os <Link to="/termos-e-condicoes" target="_blank">Termos e Condições</Link> e
                          a <Link to="/politica-de-privacidade" target="_blank">Política de Privacidade</Link>,
                          incluindo o tratamento dos dados de saúde que partilhar para efeitos da consulta. Tratando-se
                          de consulta destinada a menor, declaro ser titular das responsabilidades parentais ou estar
                          autorizado.
                          {isOnline && ` Confirmo que esta marcação implica uma obrigação de pagamento de ${priceNow}€.`}
                        </span>
                      </label>
                    </>
                  )}

                  {formError && <div className="form-error-msg" role="alert">{formError}</div>}

                </motion.div>
              </AnimatePresence>

              {/* Navigation */}
              <div className="form-nav">
                {step > 1 && (
                  <button type="button" className="btn-secondary" onClick={() => goToStep(step - 1)}>
                    ← Anterior
                  </button>
                )}
                {step < TOTAL_STEPS ? (
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={!canProceed()}
                    onClick={() => goToStep(step + 1)}
                  >
                    Seguinte →
                  </button>
                ) : (
                  <button
                    type="button"
                    className="btn-primary"
                    disabled={!canProceed() || submitting}
                    onClick={handleSubmit}
                  >
                    {submitting ? 'A processar...' : isOnline ? 'Pagar e marcar' : 'Confirmar Marcação'}
                  </button>
                )}
              </div>
            </motion.div>

          ) : (

            // ======= LOOKUP TAB =======
            <motion.div key="verificar" id="booking-panel" role="tabpanel" aria-labelledby="tab-verificar" initial={{ opacity: 0 }} animate={{ opacity: 1 }} exit={{ opacity: 0 }}>
              <div className="lookup-wrapper">
                <h2 className="lookup-title">Verificar Marcação</h2>
                <p className="lookup-sub">Introduza a referência (ex: IB-XXXXXXXX) e o email utilizado na marcação.</p>

                <form className="lookup-form" onSubmit={handleLookup}>
                  <div className="p-field">
                    <label htmlFor="lk-ref">Referência</label>
                    <input
                      id="lk-ref"
                      type="text"
                      value={lookupRef}
                      onChange={e => setLookupRef(e.target.value.toUpperCase())}
                      placeholder="IB-XXXXXXXX"
                      required
                    />
                  </div>
                  <div className="p-field">
                    <label htmlFor="lk-email">Email</label>
                    <input
                      id="lk-email"
                      type="email"
                      value={lookupEmail}
                      onChange={e => setLookupEmail(e.target.value)}
                      placeholder="O email usado na marcação"
                      required
                    />
                  </div>
                  {lookupError && <div className="form-error-msg" role="alert">{lookupError}</div>}
                  <button type="submit" className="btn-primary" disabled={lookupLoading}>
                    {lookupLoading ? 'A procurar...' : 'Verificar'}
                  </button>
                </form>

                {lookupResult && (
                  <motion.div
                    className="lookup-result"
                    initial={{ opacity: 0, y: 16 }}
                    animate={{ opacity: 1, y: 0 }}
                  >
                    <div className="lr-header">
                      <span className="lr-ref">{lookupResult.reference}</span>
                      <span className={`lr-status ${bookingStatusInfo(lookupResult).cls}`}>
                        {bookingStatusInfo(lookupResult).label}
                      </span>
                    </div>

                    <div className="lr-grid">
                      <div className="lr-row"><span>Nome</span><strong>{lookupResult.nome}</strong></div>
                      <div className="lr-row"><span>Consulta</span><strong>{lookupResult.tipo_consulta}</strong></div>
                      <div className="lr-row"><span>Regime</span><strong>{lookupResult.regime}{lookupResult.local_consulta ? ` — ${lookupResult.local_consulta}` : ''}</strong></div>
                      <div className="lr-row"><span>Data</span><strong>{fmtDate(lookupResult.slot_date)}</strong></div>
                      <div className="lr-row"><span>Hora</span><strong>{lookupResult.slot_time} (hora dos Açores)</strong></div>
                      <div className="lr-row"><span>Duração</span><strong>{fmtDuration(lookupResult.duration_minutes)}</strong></div>
                      <div className="lr-row"><span>Preço</span><strong>{lookupResult.price}€</strong></div>
                      {paymentLabel(lookupResult) && (
                        <div className="lr-row"><span>Pagamento</span><strong>{paymentLabel(lookupResult)}</strong></div>
                      )}
                    </div>

                    {lookupResult.status === 'revisao' && (
                      <div className="lr-note">
                        A disponibilidade da nutricionista alterou-se e esta marcação necessita de revisão.
                        A nutricionista entrará em contacto para combinar uma nova data.
                      </div>
                    )}

                    {(lookupResult.status === 'confirmado' || lookupResult.status === 'pendente') && !lookupIsPast && !cancelConfirm && !editMode && !editSent && (
                      <div className="lr-actions">
                        <button className="btn-outline" onClick={() => setEditMode(true)}>
                          Pedir Alteração
                        </button>
                        <button className="btn-danger" onClick={() => setCancelConfirm(true)}>
                          Cancelar Consulta
                        </button>
                      </div>
                    )}

                    {cancelConfirm && (
                      <div className="confirm-box">
                        <p>Tem a certeza que deseja cancelar a consulta de <strong>{lookupResult.nome}</strong> a <strong>{fmtDate(lookupResult.slot_date)}</strong> às <strong>{lookupResult.slot_time}</strong>?</p>
                        {cancelPaymentNote(lookupResult) && <p className="cancel-payment-note">{cancelPaymentNote(lookupResult)}</p>}
                        <div className="confirm-actions">
                          <button className="btn-danger" onClick={handleCancel} disabled={cancelLoading}>
                            {cancelLoading ? 'A cancelar...' : 'Confirmar cancelamento'}
                          </button>
                          <button className="btn-outline" onClick={() => setCancelConfirm(false)}>
                            Voltar
                          </button>
                        </div>
                      </div>
                    )}

                    {editMode && (
                      <form className="edit-form" onSubmit={handleEditRequest}>
                        <p className="edit-intro">Descreva a alteração pretendida. A nutricionista entrará em contacto para confirmar.</p>
                        <div className="p-field">
                          <label htmlFor="lk-mensagem">Mensagem</label>
                          <textarea
                            id="lk-mensagem"
                            value={editMessage}
                            onChange={e => setEditMessage(e.target.value)}
                            placeholder="Ex: Gostaria de alterar para a semana seguinte, de preferência quarta-feira..."
                            rows={3}
                            maxLength={2000}
                            required
                          />
                        </div>
                        <div className="confirm-actions">
                          <button type="submit" className="btn-primary" disabled={editLoading || !editMessage.trim()}>
                            {editLoading ? 'A enviar...' : 'Enviar Pedido'}
                          </button>
                          <button type="button" className="btn-outline" onClick={() => setEditMode(false)}>
                            Cancelar
                          </button>
                        </div>
                      </form>
                    )}

                    {editSent && (
                      <div className="edit-sent">
                        Pedido de alteração enviado. Será contactado em breve pela nutricionista.
                      </div>
                    )}

                    {lookupResult.status === 'cancelado' && (
                      <div className="cancelled-notice">
                        <p>Esta consulta foi cancelada.</p>
                        <button className="btn-outline" onClick={() => setActiveTab('nova')}>
                          Fazer nova marcação
                        </button>
                      </div>
                    )}
                  </motion.div>
                )}
              </div>
            </motion.div>

          )}
        </AnimatePresence>
      </div>
      </main>

      <footer className="booking-footer">
        <p>IB Nutrição · Inês Bandarra · Nutricionista Materno-Infantil &amp; Pediátrica</p>
        <p>Ilha Terceira, Açores · <a href={`mailto:${ENTITY.email}`}>{ENTITY.email}</a></p>
        <p className="booking-footer-legal">
          <Link to="/politica-de-privacidade">Política de Privacidade</Link>
          <span aria-hidden="true">·</span>
          <Link to="/termos-e-condicoes">Termos e Condições</Link>
        </p>
      </footer>
    </div>
  );
}
