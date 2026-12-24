'use client';
import { use, useEffect, useState } from 'react';
import type { SessionView } from '@forma/core';
import { SetupForm } from '@/components/account-setup';
import { AuthForm } from '@/components/auth-form';
import { Studio } from '@/components/studio/studio';
import { api } from '@/lib/api';

export default function StudioPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  const [session, setSession] = useState<SessionView>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<SessionView>('session')
      .then((value) => active && setSession(value))
      .catch((err: Error) => active && setError(err.message));
    return () => {
      active = false;
    };
  }, []);
  if (error) return <main className="auth-page" role="alert"><p>{error}</p></main>;
  if (!session) return <main className="auth-page" aria-busy="true"><p role="status">Opening the design…</p></main>;
  if (session.setup) return <SetupForm email={session.setup.email} />;
  if (!session.profile) return <AuthForm />;
  return session.profile.must_change_password ? <AuthForm mode="change" /> : <Studio key={projectId} projectId={projectId} />;
}
