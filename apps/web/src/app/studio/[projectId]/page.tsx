'use client';
import { use, useEffect, useState } from 'react';
import type { Profile } from '@forma/core';
import { AuthForm } from '@/components/auth-form';
import { Studio } from '@/components/studio/studio';
import { api } from '@/lib/api';

export default function StudioPage({ params }: { params: Promise<{ projectId: string }> }) {
  const { projectId } = use(params);
  const [session, setSession] = useState<{ profile: Profile | null; configured: boolean }>();
  const [error, setError] = useState('');
  useEffect(() => {
    let active = true;
    api<{ profile: Profile | null; configured: boolean }>('session')
      .then((value) => active && setSession(value))
      .catch((err: Error) => active && setError(err.message));
    return () => {
      active = false;
    };
  }, []);
  if (error) return <main className="auth-page" role="alert"><p>{error}</p></main>;
  if (!session) return <main className="auth-page" aria-busy="true"><p role="status">Opening the design…</p></main>;
  if (!session.profile) return <AuthForm />;
  return session.profile.must_change_password ? <AuthForm changePassword /> : <Studio key={projectId} projectId={projectId} />;
}
