import { useEffect, useRef } from 'react';
import { createPortal } from 'react-dom';
import { motion, useDragControls, useReducedMotion } from 'framer-motion';
import { fade, usePanelMotion } from './motion';
import { X } from 'lucide-react';
import { useDialogFocus } from './useDialogFocus';

// Bottom sheet on phones (drag the handle down to close), centred panel on wider
// screens. Escape and a click on the backdrop close it, like the panel's modals.
// Render it inside <AnimatePresence> so it also slides out.
export default function Sheet({ title, onClose, children, footer }) {
  const ref = useRef(null);
  const reduce = useReducedMotion();
  const drag = useDragControls();
  const panel = usePanelMotion();
  useDialogFocus(ref);
  useEffect(() => {
    const onKey = (e) => { if (e.key === 'Escape') onClose(); };
    window.addEventListener('keydown', onKey);
    return () => window.removeEventListener('keydown', onKey);
  }, [onClose]);

  // Portalled: a transformed ancestor (tab animation, drag) would trap position:fixed.
  return createPortal(
    <motion.div className="sheet-backdrop" role="presentation" {...fade}
                onClick={(e) => { if (e.target === e.currentTarget) onClose(); }}>
      <motion.div className="sheet-slide" {...panel}>
      <motion.div
        ref={ref} className="sheet" role="dialog" aria-modal="true" aria-label={title}
        drag={reduce ? false : 'y'} dragControls={drag} dragListener={false}
        dragConstraints={{ top: 0, bottom: 0 }} dragElastic={{ top: 0, bottom: 0.7 }}
        onDragEnd={(e, info) => { if (info.offset.y > 110 || info.velocity.y > 600) onClose(); }}
      >
        <div className="sheet-grab" aria-hidden="true" onPointerDown={(e) => drag.start(e)}><span /></div>
        <div className="sheet-head" onPointerDown={(e) => drag.start(e)}>
          <h3>{title}</h3>
          <button type="button" className="sheet-x" aria-label="Fechar" onClick={onClose}
                  onPointerDown={(e) => e.stopPropagation()}><X size={20} /></button>
        </div>
        <div className="sheet-body">{children}</div>
        {footer && <div className="sheet-foot">{footer}</div>}
      </motion.div>
      </motion.div>
    </motion.div>,
    document.body,
  );
}
