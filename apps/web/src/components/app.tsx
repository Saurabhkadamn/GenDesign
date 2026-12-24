'use client';
import { useEffect, useState } from 'react';
import type { SessionView } from '@forma/core';
import { Home } from '@/components/home';
import { AuthForm } from '@/components/auth-form';
import { Invitation, SetupForm } from '@/components/account-setup';
import { api } from '@/lib/api';
import { remember } from '@/lib/member';

/** The signed-in application, or the form that leads to it. */
export function App() {
  const [session, setSession] = useState<SessionView>();
  const [error, setError] = useState('');
  useEffect(() => {
    const controller = new AbortController();
    api<SessionView>('session', { signal: controller.signal })
      .then((s) => { remember(Boolean(s.profile || s.setup)); setSession(s); }).catch((err: Error) => {
        if (!controller.signal.aborted) setError(err.message);
      });
    return () => controller.abort();
  }, []);
  if (error) return <main className="auth-page"><div className="auth-card" role="alert"><h1>Connection interrupted.</h1><p>{error}</p><button className="primary-btn" onClick={() => window.location.reload()}>Try again</button></div></main>;
  if (!session) return <main className="auth-page" aria-busy="true"><p role="status">Opening your workspace…</p></main>;
  if (!session.configured) return <Home profile={null} configured={false} />;
  if (session.setup) return <SetupForm email={session.setup.email} />;
  if (!session.profile) return <AuthForm />;
  if (session.profile.must_change_password) return <AuthForm mode="change" />;
  return new URLSearchParams(window.location.search).get('invite') ? <Invitation /> : <Home profile={session.profile} configured />;
}
