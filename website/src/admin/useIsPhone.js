import { useSyncExternalStore } from 'react';

const QUERY = '(max-width: 720px)';
const subscribe = (cb) => {
  const mq = window.matchMedia(QUERY);
  mq.addEventListener('change', cb);
  return () => mq.removeEventListener('change', cb);
};

// Same breakpoint as admin.css, so markup and styles switch together.
export function useIsPhone() {
  return useSyncExternalStore(subscribe, () => window.matchMedia(QUERY).matches, () => false);
}
