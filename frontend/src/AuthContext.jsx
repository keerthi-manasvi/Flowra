import { createContext, useContext, useEffect, useMemo, useState } from 'react';
import { supabase } from './supabase.js';

const AuthContext = createContext(null);
const GMAIL_ADDRESS = /^[^@\s]+@gmail\.com$/i;

function requireSupabase() {
  if (!supabase) {
    throw new Error('Supabase authentication is not configured. Check the frontend environment settings.');
  }
}

function normalizeGmail(email) {
  const normalizedEmail = email.trim().toLowerCase();
  if (!GMAIL_ADDRESS.test(normalizedEmail)) {
    throw new Error('Use a valid @gmail.com address.');
  }
  return normalizedEmail;
}

export function AuthProvider({ children }) {
  const [session, setSession] = useState(null);
  const [loading, setLoading] = useState(true);
  const [initializationError, setInitializationError] = useState('');

  useEffect(() => {
    if (!supabase) {
      setLoading(false);
      return undefined;
    }

    let active = true;
    supabase.auth.getSession()
      .then(({ data, error }) => {
        if (!active) return;
        if (error) {
          setInitializationError(error.message);
          return;
        }
        setSession(data.session);
      })
      .catch((error) => {
        if (active) setInitializationError(error.message || 'Could not restore your session.');
      })
      .finally(() => {
        if (active) setLoading(false);
      });

    const { data: listener } = supabase.auth.onAuthStateChange((_event, nextSession) => {
      setSession(nextSession);
      setInitializationError('');
      setLoading(false);
    });

    return () => {
      active = false;
      listener.subscription.unsubscribe();
    };
  }, []);

  const value = useMemo(() => ({
    session,
    user: session?.user ?? null,
    loading,
    initializationError,
    configured: Boolean(supabase),
    signIn: async (email, password) => {
      requireSupabase();
      const { data, error } = await supabase.auth.signInWithPassword({
        email: normalizeGmail(email),
        password,
      });
      if (error) throw error;
      return data;
    },
    signUp: async (email, password) => {
      requireSupabase();
      const { data, error } = await supabase.auth.signUp({
        email: normalizeGmail(email),
        password,
        options: { emailRedirectTo: window.location.origin },
      });
      if (error) throw error;
      return data;
    },
    signOut: async () => {
      requireSupabase();
      const { error } = await supabase.auth.signOut();
      if (error) throw error;
    },
  }), [session, loading, initializationError]);

  return <AuthContext.Provider value={value}>{children}</AuthContext.Provider>;
}

export function useAuth() {
  const context = useContext(AuthContext);
  if (!context) throw new Error('useAuth must be used within AuthProvider');
  return context;
}
