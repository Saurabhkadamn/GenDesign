'use client';
import { useEffect, useState } from 'react';
import { post } from '@/lib/api';
import { AuthShell, SubmitButton } from './auth-form';

type Invite = { workspace: string; email: string };

/** Reads the invitation in the address, if there is one. */
function useInvitation() {
  const [token] = useState(() => new URLSearchParams(window.location.search).get('invite'));
  const [invite, setInvite] = useState<Invite | null>(null);
  const [problem, setProblem] = useState('');
  useEffect(() => {
    if (!token) return;
    let active = true;
    post<Invite>('auth/invitation', { invite: token }).then((i) => active && setInvite(i)).catch((e: Error) => active && setProblem(e.message));
    return () => { active = false; };
  }, [token]);
  return { token, invite, problem };
}

const open = () => window.location.replace('/');
const signOut = async () => { await post('auth/logout'); window.location.reload(); };

/** The last step of a new account: who you are, and the name of your workspace. */
export function SetupForm({ email }: { email: string }) {
  const { invite, problem, token } = useInvitation();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <AuthShell title={invite ? `Join “${invite.workspace}”` : 'One last step'} lead={`You are signed in as ${email}.`}>
      <form onSubmit={async (e) => {
        e.preventDefault();
        const data = new FormData(e.currentTarget);
        setBusy(true);
        setError('');
        try {
          await post('auth/workspace', invite ? { name: data.get('name'), invite: token } : { name: data.get('name'), company: data.get('company') });
          open();
        } catch (err) { setError((err as Error).message); setBusy(false); }
      }}>
        <label>Your name<input name="name" autoComplete="name" maxLength={80} required /></label>
        {!invite && <label>Company or workshop name<input name="company" autoComplete="organization" maxLength={80} required /></label>}
        {(error || problem) && <div className="error-notice" role="alert">{error || problem}</div>}
        <SubmitButton busy={busy}>{invite ? 'Join the workspace' : 'Open your workspace'}</SubmitButton>
      </form>
      <div className="auth-links"><button onClick={() => void signOut()}>Use another account</button></div>
    </AuthShell>
  );
}

/** For a person who is already signed in and opens an invitation. */
export function Invitation() {
  const { invite, problem, token } = useInvitation();
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  return (
    <AuthShell title={invite ? `Join “${invite.workspace}”?` : 'Invitation'} lead={invite ? 'You will see and edit the projects of this workspace. Your own empty workspace is left.' : problem ? 'This link cannot be used.' : 'Reading the invitation…'}>
      <form onSubmit={async (e) => {
        e.preventDefault();
        setBusy(true);
        setError('');
        try { await post('workspace/join', { invite: token }); open(); } catch (err) { setError((err as Error).message); setBusy(false); }
      }}>
        {(error || problem) && <div className="error-notice" role="alert">{error || problem}</div>}
        {invite && <SubmitButton busy={busy}>Join the workspace</SubmitButton>}
      </form>
      <div className="auth-links"><button onClick={open}>Go to my projects</button><button onClick={() => void signOut()}>Use another account</button></div>
    </AuthShell>
  );
}
