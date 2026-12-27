import { createPortal } from 'react-dom';
import { motion } from 'framer-motion';
import { fade, usePanelMotion } from './motion';

// Backdrop + panel for the panel's dialogs. Render it inside <AnimatePresence>
// so it also slides out. A click on the backdrop itself calls onDismiss.
export default function ModalFrame({ onDismiss, className = 'modal', children, ...props }) {
  const panel = usePanelMotion();
  return createPortal(
    <motion.div className="modal-backdrop" role="presentation" {...fade}
                onClick={(e) => { if (e.target === e.currentTarget) onDismiss(); }}>
      <motion.div className={className} {...panel} {...props}>{children}</motion.div>
    </motion.div>,
    document.body,
  );
}
