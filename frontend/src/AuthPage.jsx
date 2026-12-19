import { useState } from 'react';
import { supabase } from './supabase.js';

export default function AuthPage() {
  const [mode, setMode] = useState('signin');
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [message, setMessage] = useState('');
  const [error, setError] = useState('');

  const submit = async (event) => {
    event.preventDefault();
    if (busy) return;
    setBusy(true);
    setError('');
    setMessage('');
    const normalizedEmail = email.trim().toLowerCase();
    if (!/^[^@\s]+@gmail\.com$/.test(normalizedEmail)) {
      setError('Use a valid @gmail.com address.');
      setBusy(false);
      return;
    }

    try {
      const result = mode === 'signup'
        ? await supabase.auth.signUp({
            email: normalizedEmail,
            password,
            options: { emailRedirectTo: window.location.origin },
          })
        : await supabase.auth.signInWithPassword({ email: normalizedEmail, password });
      if (result.error) throw result.error;
      if (mode === 'signup' && !result.data.session) {
        setMessage('Check your Gmail inbox to confirm your account, then sign in.');
      }
    } catch (e) {
      setError(e.message || 'Authentication failed');
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-page">
      <form className="auth-card" onSubmit={submit}>
        <h1>Flowra</h1>
        <p>{mode === 'signup' ? 'Create your account with Gmail.' : 'Sign in to your conversations.'}</p>
        <label>
          Gmail address
          <input
            type="email"
            autoComplete="email"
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
            autoComplete={mode === 'signup' ? 'new-password' : 'current-password'}
            minLength={6}
            required
            value={password}
            onChange={(event) => setPassword(event.target.value)}
          />
        </label>
        {error && <p className="auth-error" role="alert">{error}</p>}
        {message && <p className="auth-message" role="status">{message}</p>}
        <button className="primary auth-submit" type="submit" disabled={busy || !supabase}>
          {busy ? 'Please wait…' : mode === 'signup' ? 'Create account' : 'Sign in'}
        </button>
        {!supabase && <p className="auth-error">Set the Supabase URL and publishable key in frontend configuration.</p>}
        <button
          className="ghost auth-switch"
          type="button"
          onClick={() => {
            setMode(mode === 'signup' ? 'signin' : 'signup');
            setError('');
            setMessage('');
          }}
        >
          {mode === 'signup' ? 'Already have an account? Sign in' : 'New to Flowra? Create an account'}
        </button>
      </form>
    </main>
  );
}
