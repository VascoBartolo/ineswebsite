import { useState } from 'react';
import { LogIn } from 'lucide-react';
import { adminApi } from './adminApi';

// Codes the backend's /api/auth/callback sends back as ?login_error=.
const LOGIN_ERRORS = {
  not_configured: 'O início de sessão com Microsoft ainda não está configurado.',
  no_access: 'Esta conta Microsoft não tem acesso ao painel.',
  expired: 'O início de sessão demorou demasiado. Tente novamente.',
  invalid: 'Não foi possível confirmar o início de sessão. Tente novamente.',
  provider_error: 'O início de sessão com Microsoft foi cancelado ou falhou. Tente novamente.',
};

function takeLoginError() {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('login_error');
  if (!code) return '';
  params.delete('login_error');
  const rest = params.toString();
  window.history.replaceState(null, '', window.location.pathname + (rest ? `?${rest}` : ''));
  return LOGIN_ERRORS[code] || LOGIN_ERRORS.invalid;
}

export default function AdminLogin({ config, onSuccess }) {
  const [password, setPassword] = useState('');
  const [error, setError] = useState(takeLoginError);
  const [busy, setBusy] = useState(false);
  // Unknown config (session check failed): keep the password form, as before.
  const passwordLogin = config?.password_login !== false;

  const microsoft = () => {
    if (!config?.entra) { setError(LOGIN_ERRORS.not_configured); return; }
    // Full-page navigation: the tenant's sign-in page, then back to this same /admin URL.
    const next = window.location.pathname + window.location.search;
    window.location.assign(`/api/auth/start?next=${encodeURIComponent(next)}`);
  };

  const submit = async (e) => {
    e.preventDefault();
    setBusy(true); setError('');
    try {
      await adminApi.login(password);
      onSuccess();
    } catch (e) {
      setError(
        e.message === 'rate_limited' ? 'Demasiadas tentativas. Tente novamente mais tarde.'
          : e.message === 'unauthorized' ? 'Palavra-passe incorreta.'
            : e.message === 'password_login_disabled' ? 'A entrada com palavra-passe está desativada.'
              : 'Não foi possível entrar. Verifique a ligação e tente novamente.',
      );
    } finally {
      setBusy(false);
    }
  };

  return (
    <div className="admin-login">
      <div className="admin-login-card">
        <img src="/images/vermelho-128.webp" alt="IB Nutrição" className="admin-login-logo" />
        <h1>Painel de Administração</h1>
        <p>Entra com a tua conta Microsoft para continuar.</p>
        <button type="button" className="admin-login-ms" onClick={microsoft} disabled={busy}>
          <LogIn size={18} aria-hidden="true" /> Entrar com Microsoft
        </button>
        {passwordLogin && (
          <form className="admin-login-form" onSubmit={submit}>
            <span className="admin-login-divider">ou com a palavra-passe</span>
            <input
              type="password" value={password}
              onChange={(e) => setPassword(e.target.value)}
              placeholder="Palavra-passe"
              aria-label="Palavra-passe"
              autoComplete="current-password"
            />
            <button type="submit" className="admin-login-alt" disabled={busy}>{busy ? 'A entrar…' : 'Entrar'}</button>
          </form>
        )}
        {error && <span className="admin-login-error" role="alert">{error}</span>}
      </div>
    </div>
  );
}
