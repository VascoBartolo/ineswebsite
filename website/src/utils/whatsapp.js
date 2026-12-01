import { PRACTICE_TZ } from './practiceTime';

// wa.me wants the number as international digits; 9 digits is a Portuguese number.
// Anything it cannot read opens WhatsApp without a recipient, to pick the contact.
export function whatsappUrl(phone, text) {
  let digits = String(phone || '').replace(/\D/g, '');
  if (digits.startsWith('00')) digits = digits.slice(2);
  if (digits.length === 9) digits = `351${digits}`;
  return `https://wa.me/${digits.length >= 11 ? digits : ''}?text=${encodeURIComponent(text)}`;
}

// The API's naive-UTC timestamps, in practice (Azores) time.
export function fmtPracticeDateTime(iso) {
  return new Date(`${iso}Z`).toLocaleString('pt-PT', {
    day: 'numeric', month: 'long', hour: '2-digit', minute: '2-digit', timeZone: PRACTICE_TZ,
  });
}

export function payMessage(b, url) {
  const day = new Date(`${b.slot_date}T12:00:00Z`).toLocaleDateString('pt-PT', { day: 'numeric', month: 'long', timeZone: 'UTC' });
  const lines = [`Olá ${b.nome}, segue o link para o pagamento da consulta de ${day} às ${b.slot_time} (hora dos Açores):`, url];
  if (b.pay_deadline) lines.push(`O pagamento pode ser feito até ${fmtPracticeDateTime(b.pay_deadline)}.`);
  return lines.join('\n');
}
