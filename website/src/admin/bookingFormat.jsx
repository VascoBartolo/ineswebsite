// Booking labels and formatters shared by the bookings list and the client profile.
import { Check, Clock, Wallet } from 'lucide-react';
import { PRACTICE_TZ } from '../utils/practiceTime';

export const REGIME_LABEL = { presencial: 'Presencial', online: 'Online' };
export const STATUS_LABEL = { pendente: 'Pendente', confirmado: 'Confirmado', revisao: 'Necessita Alteração', cancelado: 'Cancelado', aguarda_pagamento: 'A aguardar pagamento' };
export const STATUS_CLS = { pendente: 'pend', confirmado: 'ok', revisao: 'rev', cancelado: 'canc', aguarda_pagamento: 'pend' };
export const PAY_LABEL = { pending: 'A aguardar pagamento', authorized: 'Cativo', paid: 'Pago', refunded: 'Reembolsado', released: 'Cativação anulada', expired: 'Checkout expirado' };

export function fmtDate(iso) {
  const d = new Date(iso + 'T00:00:00');
  return d.toLocaleDateString('pt-PT', { day: 'numeric', month: 'short', year: 'numeric' });
}
// capture_before is naive UTC from the API; shown in practice time.
export function fmtDeadline(iso) {
  return new Date(iso + 'Z').toLocaleString('pt-PT', { day: 'numeric', month: 'short', hour: '2-digit', minute: '2-digit', timeZone: 'Atlantic/Azores' });
}
export function payLine(b) {
  let s = `${PAY_LABEL[b.payment_status] || b.payment_status}${b.payment_method_type ? ` (${b.payment_method_type})` : ''}`;
  if (b.payment_status === 'paid' && b.amount_refunded > 0) s += ` · reembolsado ${b.amount_refunded}€`;
  if (['pendente', 'revisao'].includes(b.status) && b.capture_before) s += ` · confirmar até ${fmtDeadline(b.capture_before)}`;
  if (b.status === 'aguarda_pagamento' && b.pay_deadline) s += ` · pagar até ${fmtDeadline(b.pay_deadline)}`;
  if (b.status === 'aguarda_pagamento' && b.pay_clicked_at) s += ` · clicou em pagar ${fmtDeadline(b.pay_clicked_at)}`;
  return s;
}
// In-person payments aren't tracked by the app: a neutral tag, not the green of "Pago".
export function payBadge(b) {
  if (b.regime !== 'online') return <span className="pill pay pay-site"><Wallet size={12} aria-hidden="true" />Paga na consulta</span>;
  return b.paid_in_full
    ? <span className="pill pay ok"><Check size={12} aria-hidden="true" />Pago</span>
    : <span className="pill pay pend"><Clock size={12} aria-hidden="true" />Por pagar</span>;
}
export function fmtDur(min) { const h = Math.floor(min / 60), m = min % 60; return h && m ? `${h}h${m}` : h ? `${h}h` : `${m}m`; }

export const practiceToday = () => new Date().toLocaleDateString('sv-SE', { timeZone: PRACTICE_TZ });

const GROUPS = ['Hoje', 'Amanhã', 'Próximos 7 dias', 'Mais tarde', 'Passadas'];
function groupOf(iso, today) {
  if (iso < today) return 'Passadas';
  const days = Math.round((new Date(iso) - new Date(today)) / 86400000);
  return days === 0 ? 'Hoje' : days === 1 ? 'Amanhã' : days <= 7 ? 'Próximos 7 dias' : 'Mais tarde';
}
// Upcoming groups read soonest first; past ones most recent first.
export function groupByWhen(bookings, today = practiceToday()) {
  const key = (b) => `${b.slot_date} ${b.slot_time}`;
  return GROUPS.map((label) => {
    const rows = bookings.filter((b) => groupOf(b.slot_date, today) === label)
      .sort((a, b) => (label === 'Passadas' ? key(b).localeCompare(key(a)) : key(a).localeCompare(key(b))));
    return { label, rows };
  }).filter((g) => g.rows.length);
}

// Who the consultation is for: the children on a baby booking, else the adult.
export const patientName = (b) => (b.children?.length ? b.children.map((k) => k.nome).join(' e ') : b.nome);
