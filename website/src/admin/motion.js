import { useReducedMotion } from 'framer-motion';
import { useIsPhone } from './useIsPhone';

const EASE_OUT = [0.32, 0.72, 0, 1];

export const fade = {
  // A closing layer lets taps through, so the next action works mid-animation.
  initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0, pointerEvents: 'none' },
  transition: { duration: 0.22, ease: EASE_OUT },
};

// Sheets and dialogs rise from the bottom edge on a phone and pop in on wider screens.
export function usePanelMotion() {
  const phone = useIsPhone();
  const reduce = useReducedMotion();
  if (reduce) return fade;
  return phone
    ? {
      initial: { y: '100%' },
      animate: { y: 0, transition: { type: 'spring', stiffness: 380, damping: 40, mass: 0.9 } },
      exit: { y: '100%', transition: { duration: 0.26, ease: EASE_OUT } },
    }
    : {
      initial: { opacity: 0, y: 18, scale: 0.97 },
      animate: { opacity: 1, y: 0, scale: 1, transition: { type: 'spring', stiffness: 420, damping: 34 } },
      exit: { opacity: 0, y: 10, scale: 0.98, transition: { duration: 0.16, ease: 'easeIn' } },
    };
}
