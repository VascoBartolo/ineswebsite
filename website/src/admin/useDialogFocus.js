import { useEffect } from 'react';

// Dialogs overlap while one slides out and the next slides in, so the scroll
// lock is counted rather than saved and restored per dialog.
let locks = 0;
let savedOverflow = '';

// Moves focus into a dialog when it opens and hands it back to whatever opened
// it when it closes, so keyboard users are never left on the page behind. The
// page behind also stops scrolling while the dialog is open.
export function useDialogFocus(dialogRef) {
  useEffect(() => {
    const opener = document.activeElement;
    const el = dialogRef.current;
    // The page scrolls on <html> (overflow-y: auto there), not on <body>.
    const root = document.documentElement;
    if (locks++ === 0) { savedOverflow = root.style.overflow; root.style.overflow = 'hidden'; }
    el?.querySelector('input, select, textarea, button')?.focus();
    return () => {
      if (--locks === 0) root.style.overflow = savedOverflow;
      // Leave focus alone if another dialog has taken it in the meantime.
      const active = document.activeElement;
      if (!active || active === document.body || el?.contains(active)) opener?.focus?.();
    };
  }, [dialogRef]);
}
