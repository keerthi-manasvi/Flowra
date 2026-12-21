import { useState } from 'react';
import { useAuth } from './AuthContext.jsx';

export default function Signup({ onSwitch }) {
  const { signUp, configured, initializationError } = useAuth();
  const [email, setEmail] = useState('');
  const [password, setPassword] = useState('');
  const [confirmPassword, setConfirmPassword] = useState('');
  const [busy, setBusy] = useState(false);
  const [error, setError] = useState('');
  const [message, setMessage] = useState('');

  const submit = async (event) => {
    event.preventDefault();
    if (busy) return;
    setError('');
    setMessage('');
    if (password !== confirmPassword) {
      setError('Passwords do not match.');
      return;
    }
    setBusy(true);
    try {
      const data = await signUp(email, password);
      if (!data.session) {
        setMessage('Check your Gmail inbox to confirm your account, then sign in.');
      }
    } catch (authError) {
      setError(authError.message || 'Sign up failed. Please try again.');
    } finally {
      setBusy(false);
    }
  };

  return (
    <main className="auth-page">
      <section className="auth-card auth-card-signup reveal-up">
        <header className="auth-heading">
          <p className="auth-brand">Flowra</p>
          <h1>Create your account</h1>
          <p>Start your branching conversation journey.</p>
        </header>

        {(error || initializationError || !configured) && (
          <div className="auth-notice auth-error" role="alert">
            {error || initializationError || 'Set the Supabase URL and publishable key in frontend configuration.'}
          </div>
        )}
        {message && <div className="auth-notice auth-message" role="status">{message}</div>}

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
              autoComplete="new-password"
              minLength={6}
              required
              value={password}
              onChange={(event) => setPassword(event.target.value)}
              placeholder="Create a password"
            />
          </label>
          <label>
            Confirm password
            <input
              type="password"
              autoComplete="new-password"
              minLength={6}
              required
              value={confirmPassword}
              onChange={(event) => setConfirmPassword(event.target.value)}
              placeholder="Confirm your password"
            />
          </label>
          <button className="auth-submit" type="submit" disabled={busy || !configured}>
            {busy ? 'Please wait…' : 'Create Account'}
          </button>
        </form>

        <div className="auth-divider"><span>Gmail email and password</span></div>
        <p className="auth-switch">
          Already have an account?{' '}
          <button type="button" onClick={onSwitch}>Sign in</button>
        </p>
      </section>
    </main>
  );
}
