import AuthPage from './AuthPage.jsx';
import { useAuth } from './AuthContext.jsx';

export default function ProtectedRoute({ children }) {
  const { user, loading } = useAuth();
  if (loading) return <div className="auth-loading" role="status">Loading Flowra…</div>;
  if (!user) return <AuthPage />;
  return children;
}
