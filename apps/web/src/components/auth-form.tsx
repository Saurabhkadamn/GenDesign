'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { ArrowUpRight, LoaderCircle, ShieldCheck } from 'lucide-react';
import { api, post } from '@/lib/api';
import { PRODUCT, TAGLINE } from '@/lib/brand';
import { BrandMark } from './brand-mark';

export type Mode = 'signin' | 'signup' | 'code' | 'forgot' | 'reset' | 'change';
const TEXT: Record<Mode, { title: string; lead: string; button: string }> = {
  signin: { title: 'Sign in', lead: `${TAGLINE}.`, button: 'Sign in' },
  signup: { title: 'Create your account', lead: 'Start with the free trial. No card is needed.', button: 'Create account' },
  code: { title: 'Enter the code', lead: 'We sent a code to your email address. Look in the spam folder too. If the email has a link and no code, open the link and then sign in.', button: 'Confirm' },
  forgot: { title: 'Forgot your password?', lead: 'Enter your email address. If it has an account, we send a code to it.', button: 'Send the code' },
  reset: { title: 'Choose a new password', lead: 'Enter the code from the email and a new password.', button: 'Save password' },
  change: { title: 'Choose a new password', lead: 'Set a new password before opening your workspace.', button: 'Save password' },
};

export function AuthShell({ title, lead, children }: { title: string; lead: string; children: React.ReactNode }) {
  return (
    <main className="auth-page">
      <Link className="auth-brand" href="/"><BrandMark /><span>{PRODUCT}</span></Link>
      <div className="auth-card"><h1>{title}</h1><p>{lead}</p>{children}</div>
    </main>
  );
}

export function SubmitButton({ busy, children }: { busy: boolean; children: React.ReactNode }) {
  return <button className="primary-btn" disabled={busy}>{busy ? <LoaderCircle className="spin" size={16} /> : <ArrowUpRight size={17} />} {children}</button>;
}

/** Everything a person can do before they are signed in, on one card. */
export function AuthForm({ mode: first = 'signin' }: { mode?: Mode }) {
  const [query] = useState(() => new URLSearchParams(window.location.search));
  const invite = query.get('invite');
  const [mode, setMode] = useState<Mode>(first === 'signin' && query.has('signup') ? 'signup' : first);
  const [email, setEmail] = useState('');
  const [error, setError] = useState(query.get('signin') === 'failed' ? 'The Google sign-in was not completed. Please try again.' : '');
  const [notice, setNotice] = useState('');
  const [busy, setBusy] = useState(false);
  const [offer, setOffer] = useState({ signups: false, google: false, public: false });
  const [host, setHost] = useState('');

  useEffect(() => {
    if (first === 'change') return;
    let active = true;
    api<typeof offer>('auth/options').then((o) => active && setOffer(o)).catch(() => undefined);
    if (invite)
      post<{ workspace: string; email: string }>('auth/invitation', { invite })
        .then((i) => { if (active) { setHost(i.workspace); setEmail(i.email); setMode('signup'); } })
        .catch((e: Error) => active && setError(e.message));
    return () => { active = false; };
  }, [first, invite]);

  const go = (next: Mode, message = '') => { setMode(next); setError(''); setNotice(message); };
  const act = async (work: () => Promise<void>) => {
    setBusy(true);
    setError('');
    setNotice('');
    try { await work(); } catch (e) { setError((e as Error).message); } finally { setBusy(false); }
  };
  const enter = () => (invite ? window.location.reload() : window.location.replace('/'));
  const submit = (form: HTMLFormElement) => {
    const data = new FormData(form), password = data.get('password'), code = data.get('code');
    return act(async () => {
      if (mode === 'signin') { await post('auth/login', { email, password }); enter(); }
      if (mode === 'change') { await post('auth/password', { password }); enter(); }
      if (mode === 'signup') {
        const { next } = await post<{ next: string }>('auth/signup', { email, password, invite });
        if (next === 'setup') enter(); else go('code');
      }
      if (mode === 'code') { await post('auth/verify', { email, code }); enter(); }
      if (mode === 'forgot') { await post('auth/recover', { email }); go('reset'); }
      if (mode === 'reset') { await post('auth/reset', { email, code, password }); enter(); }
    });
  };
  const text = TEXT[mode], makes = ['signup', 'reset', 'change'].includes(mode);

  return (
    <AuthShell title={text.title} lead={mode === 'signup' && host ? `You are invited to the workspace “${host}”.` : text.lead}>
      <form key={mode} onSubmit={(e) => { e.preventDefault(); void submit(e.currentTarget); }}>
        {mode !== 'change' && <label>Email address<input name="email" type="email" autoComplete="email" placeholder="you@company.com" required maxLength={254}
          readOnly={Boolean(host) && mode !== 'signin'} value={email} onChange={(e) => setEmail(e.target.value)} /></label>}
        {(mode === 'code' || mode === 'reset') && <label>Code from the email<input name="code" inputMode="numeric" autoComplete="one-time-code" pattern="\s*[0-9]{6,10}\s*" title="The numbers from the email" required autoFocus /></label>}
        {mode !== 'code' && mode !== 'forgot' && <label>{mode === 'reset' || mode === 'change' ? 'New password' : 'Password'}
          <input name="password" type="password" minLength={makes ? 12 : 1} maxLength={makes ? 128 : 256} autoComplete={makes ? 'new-password' : 'current-password'} required /></label>}
        {makes && <small>Use at least 12 characters.</small>}
        {mode === 'signup' && offer.public && <small>With an account you accept the <a href="/terms" target="_blank">terms</a> and the <a href="/privacy" target="_blank">privacy page</a>.</small>}
        {error && <div className="error-notice" role="alert">{error}</div>}
        {notice && <p className="auth-notice" role="status">{notice}</p>}
        <SubmitButton busy={busy}>{text.button}</SubmitButton>
      </form>
      {offer.google && (mode === 'signin' || (mode === 'signup' && !host)) && <a className="export-btn auth-wide" href="/api/auth/google">Continue with Google</a>}
      <div className="auth-links">
        {mode === 'signin' && <><button onClick={() => go('forgot')}>Forgot your password?</button>
          {(offer.signups || host) && <button onClick={() => go('signup')}>Create an account</button>}</>}
        {mode === 'signup' && <><button onClick={() => go('code')}>I have a code</button><button onClick={() => go('signin')}>I have an account</button></>}
        {mode === 'code' && <button disabled={busy || !email} onClick={() => void act(async () => { await post('auth/resend', { email }); setNotice('We sent a new code.'); })}>Send a new code</button>}
        {['code', 'forgot', 'reset'].includes(mode) && <button onClick={() => go('signin')}>Back to sign in</button>}
      </div>
      {mode === 'signin' && !offer.signups && <div className="auth-note"><ShieldCheck size={15} /> Private access. An administrator or a workspace owner gives you an account.</div>}
    </AuthShell>
  );
}
