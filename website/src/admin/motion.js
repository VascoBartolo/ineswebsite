import { useReducedMotion } from 'framer-motion';
import { useIsPhone } from './useIsPhone';

const EASE_OUT = [0.32, 0.72, 0, 1];

export const fade = {
  // A closing layer lets taps through, so the next action works mid-animation.
  initial: { opacity: 0 }, animate: { opacity: 1 }, exit: { opacity: 0, pointerEvents: 'none' },
  transition: { duration: 0.22, ease: EASE_OUT },
};

// Sheets and dialogs rise from the bottom edge on a phone and pop in on wider screens.
// Only `transform` and `opacity`, as plain values: Motion hands those to the browser's
// compositor, so a busy JS thread (React mounting the sheet's content) can't make them stutter.
// Separate x/y/scale values would be animated frame by frame in JS instead.
export function usePanelMotion() {
  const phone = useIsPhone();
  const reduce = useReducedMotion();
  if (reduce) return fade;
  return phone
    ? {
      initial: { transform: 'translateY(100%)' },
      animate: { transform: 'translateY(0%)', transition: { duration: 0.36, ease: EASE_OUT } },
      exit: { transform: 'translateY(100%)', transition: { duration: 0.22, ease: [0.4, 0, 1, 1] } },
    }
    : {
      initial: { opacity: 0, transform: 'translateY(18px) scale(0.97)' },
      animate: { opacity: 1, transform: 'translateY(0px) scale(1)', transition: { duration: 0.26, ease: EASE_OUT } },
      exit: { opacity: 0, transform: 'translateY(10px) scale(0.98)', transition: { duration: 0.16, ease: 'easeIn' } },
    };
}
