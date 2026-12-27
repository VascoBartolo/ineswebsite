import { useEffect, useState } from 'react';
import { Bell, BellOff, Download } from 'lucide-react';
import { currentSubscription, disablePush, enablePush, pushSupported } from './push';

const standalone = () => window.matchMedia('(display-mode: standalone)').matches || navigator.standalone === true;
const isIos = () => /iphone|ipad|ipod/i.test(navigator.userAgent);
const HINT_KEY = 'ib-admin-ios-hint';

// Header buttons: turn notifications on/off on this device, and install the app.
export default function AppControls({ onToast }) {
  const [push, setPush] = useState(null); // null = unknown/unsupported, true/false = on/off
  const [busy, setBusy] = useState(false);
  const [installEvt, setInstallEvt] = useState(null);
  const [iosHint, setIosHint] = useState(() => isIos() && !standalone() && !localStorage.getItem(HINT_KEY));

  useEffect(() => {
    if (pushSupported()) currentSubscription().then((s) => setPush(!!s)).catch(() => setPush(false));
    const onPrompt = (e) => { e.preventDefault(); setInstallEvt(e); };
    window.addEventListener('beforeinstallprompt', onPrompt);
    return () => window.removeEventListener('beforeinstallprompt', onPrompt);
  }, []);

  const togglePush = async () => {
    setBusy(true);
    try {
      if (push) { await disablePush(); setPush(false); onToast({ message: 'Notificações desligadas neste dispositivo.', tone: 'ok' }); }
      else { await enablePush(); setPush(true); onToast({ message: 'Notificações ligadas neste dispositivo.', tone: 'ok' }); }
    } catch (e) {
      const msg = e.message === 'denied' ? 'As notificações estão bloqueadas nas definições do navegador.'
        : e.message === 'unavailable' ? 'As notificações ainda não estão configuradas no servidor.'
        : 'Não foi possível alterar as notificações.';
      onToast({ message: msg, tone: 'err' });
    } finally { setBusy(false); }
  };

  const install = async () => {
    installEvt.prompt();
    await installEvt.userChoice.catch(() => {});
    setInstallEvt(null);
  };
  const closeHint = () => { localStorage.setItem(HINT_KEY, '1'); setIosHint(false); };

  // On iPhone, push needs the app on the home screen first (iOS 16.4+).
  const canPush = push !== null && !(isIos() && !standalone());
  return (
    <>
      {installEvt && (
        <button type="button" className="admin-icon-btn" onClick={install} aria-label="Instalar app" title="Instalar app">
          <Download size={19} />
        </button>
      )}
      {canPush && (
        <button type="button" className={`admin-icon-btn${push ? ' on' : ''}`} onClick={togglePush} disabled={busy}
                aria-pressed={push} aria-label={push ? 'Desligar notificações' : 'Ligar notificações'}
                title={push ? 'Notificações ligadas' : 'Ligar notificações'}>
          {push ? <Bell size={19} /> : <BellOff size={19} />}
        </button>
      )}
      {iosHint && (
        <div className="ios-hint" role="note">
          <span>Para usar como app e receber notificações: toque em <strong>Partilhar</strong> e depois em <strong>Adicionar ao ecrã principal</strong>.</span>
          <button type="button" className="sheet-x" aria-label="Fechar" onClick={closeHint}>×</button>
        </div>
      )}
    </>
  );
}
