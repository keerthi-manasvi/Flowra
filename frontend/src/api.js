import { supabase } from './supabase.js';

const API_BASE = (import.meta.env.VITE_API_URL || '').replace(/\/+$/, '');
const apiUrl = (path) => `${API_BASE}${path.startsWith('/') ? path : `/${path}`}`;

export async function apiRequest(method, path, body) {
  if (!supabase) throw new Error('Supabase frontend configuration is missing');
  const { data, error } = await supabase.auth.getSession();
  if (error) throw new Error(error.message);
  const token = data.session?.access_token;
  if (!token) throw new Error('Please sign in again');

  const response = await fetch(apiUrl(path), {
    method,
    headers: {
      Authorization: `Bearer ${token}`,
      ...(body ? { 'Content-Type': 'application/json' } : {}),
    },
    body: body ? JSON.stringify(body) : undefined,
  });
  const result = await response.json().catch(() => ({}));
  if (!response.ok) {
    throw new Error(typeof result.detail === 'string' ? result.detail : response.statusText);
  }
  return result;
}

export const apiGet = (path) => apiRequest('GET', path);
export const apiPost = (path, body) => apiRequest('POST', path, body);
