import { useState } from 'react';
import { useAuth } from './AuthContext.jsx';

export default function Login({ onSwitch }) {
  const { signIn, configured, initializationError } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');

  const submit = async (event) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    try {
      await signIn(email, password);
    } catch (authError) {
      setError(authError.message || 'Sign in failed. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-page">
      <section className="auth-card auth-card-login reveal-up">
        <header className="auth-heading">
          <p className="auth-brand">Flowra</p>
          <h1>Welcome Back!</h1>
          <p>Sign in to your conversations.</p>
        </header>

        {(error || initializationError || !configured) && (
          <div className="auth-notice auth-error" role="alert">
            {error || initializationError || 'Set the Supabase URL and publishable key in frontend configuration.'}
          </div>
        )}

        <form className="auth-form" onSubmit={submit}>
          <label>
            Gmail address
            <input
              type="email"
              autoComplete="email"
              autoFocus
              required
              value={email}
              onChange={(event) => setEmail(event.target.value)}
              placeholder="you@gmail.com"
            />
          </label>
          <label>
            Password
            <input
              type="password"
              autoComplete="current-password"
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="Enter your password"
            />
          </label>
          <button className="auth-submit" type="submit" disabled={busy || !configured}>
            {busy ? 'Please wait…' : 'Sign In'}
          </button>
        </form>

        <div className="auth-divider"><span>Secure email sign-in</span></div>
        <p className="auth-switch">
          Don&apos;t have an account?{' '}
          <button type="button" onClick={onSwitch}>Sign up here</button>
        </p>
      </section>
    </main>
  );
}
