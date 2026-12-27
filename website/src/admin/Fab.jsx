import { createPortal } from 'react-dom';
import { motion, useReducedMotion } from 'framer-motion';
import { Plus } from 'lucide-react';
import { useIsPhone } from './useIsPhone';

// "+" action: inline on desktop, a floating button on a phone. Portalled there,
// because the tab panel's enter/exit transform would drag a fixed button along.
export default function Fab({ label, onClick }) {
  const phone = useIsPhone();
  const reduce = useReducedMotion();
  const pop = phone && !reduce;
  const btn = (
    <motion.button
      type="button" className="btn-add" onClick={onClick} aria-label={label}
      initial={pop ? { transform: 'scale(0.5)', opacity: 0 } : false}
      animate={{ transform: 'scale(1)', opacity: 1, transition: { type: 'spring', stiffness: 520, damping: 30, delay: pop ? 0.08 : 0 } }}
      exit={pop ? { transform: 'scale(0.5)', opacity: 0, transition: { duration: 0.14 } } : undefined}
      transition={{ type: 'spring', stiffness: 600, damping: 32 }}
      whileTap={reduce ? undefined : { transform: 'scale(0.92)' }}
    >
      <Plus size={18} aria-hidden="true" /><span>{label}</span>
    </motion.button>
  );
  return phone ? createPortal(btn, document.body) : btn;
}
