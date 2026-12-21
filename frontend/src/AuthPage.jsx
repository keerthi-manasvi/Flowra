import { useState } from 'react';
import Login from './Login.jsx';
import Signup from './Signup.jsx';

export default function AuthPage() {
  const [mode, setMode] = useState('signin');
  const switchTo = (nextMode) => setMode(nextMode);
  return mode === 'signup'
    ? <Signup onSwitch={() => switchTo('signin')} />
    : <Login onSwitch={() => switchTo('signup')} />;
}
