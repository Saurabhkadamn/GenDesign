'use client';
import { useRouter } from 'next/navigation';
import { useEffect, useState } from 'react';
import { ArrowRight, FolderOpen, Plus, Search, Settings, Trash2 } from 'lucide-react';
import type { Profile, Project } from '@forma/core';
import { Dialog, DialogContent, DialogDescription, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { api, post } from '@/lib/api';
import { PRODUCT } from '@/lib/brand';
import { remember } from '@/lib/member';
import { AdminPanel } from './admin-panel';
import { BrandMark } from './brand-mark';
import { ThemeButton } from './theme-button';
import { WorkspacePanel } from './workspace-panel';
import './home.css';

const SETUP = ['Supabase project, private storage and migrations', 'Administrator account and model encryption key', 'AI model and API key', 'CAD engine image'];

/** Closes the account for good. The email address is typed as the confirmation. */
function CloseAccount({ email }: { email: string }) {
  const [open, setOpen] = useState(false);
  const [typed, setTyped] = useState('');
  const [error, setError] = useState('');
  const [busy, setBusy] = useState(false);
  if (!open) return <button className="subtle-btn hm-out" onClick={() => setOpen(true)}>Delete my account…</button>;
  return (
    <form className="ws" onSubmit={async (e) => {
      e.preventDefault();
      setBusy(true);
      setError('');
      try {
        await api('account', { method: 'DELETE', body: JSON.stringify({ email: typed.trim() }) });
        remember(false);
        window.history.replaceState(null, '', '/');
        window.location.reload();
      } catch (x) { setError((x as Error).message); setBusy(false); }
    }}>
      <h3>Delete your account</h3>
      <p className="muted-copy">This cannot be undone. If you own the workspace, all its projects and files are deleted, and AI use that you bought is lost. Projects that you made in another person&apos;s workspace stay there.</p>
      {error && <p className="hm-notice bad" role="alert">{error}</p>}
      <label className="ws-field">Type {email} to confirm<input value={typed} onChange={(e) => setTyped(e.target.value)} type="email" autoComplete="off" required /></label>
      <div className="ws-row"><button type="button" className="export-btn" onClick={() => setOpen(false)}>Keep my account</button>
        <button className="danger-btn" disabled={busy || typed.trim().toLowerCase() !== email.toLowerCase()}>{busy ? 'Deleting…' : 'Delete everything'}</button></div>
    </form>
  );
}

function SettingsDialog({ profile, configured, onClose }: { profile: Profile | null; configured: boolean; onClose: () => void }) {
  return (
    <Dialog open onOpenChange={(open) => !open && onClose()}>
      <DialogContent className="settings-dialog">
        <DialogHeader><DialogTitle>Settings</DialogTitle><DialogDescription>{profile?.role === 'admin' ? 'AI models, limits, people and customers.' : 'Your workspace, plan and people.'}</DialogDescription></DialogHeader>
        {profile?.role === 'admin' ? <AdminPanel /> : configured ? (
          <><WorkspacePanel self={profile?.id} />
            <button className="export-btn hm-out" onClick={async () => { await post('auth/logout'); window.location.reload(); }}>Sign out</button>
            {profile && <CloseAccount email={profile.email} />}</>
        ) : (
          <div className="hm-stack"><p>These services must be set up on the server first:</p><ol>{SETUP.map((text) => <li key={text}>{text}</li>)}</ol></div>
        )}
      </DialogContent>
    </Dialog>
  );
}

/** The first page: your projects. Opening one always leads to the Design Studio. */
export function Home({ profile, configured }: { profile: Profile | null; configured: boolean }) {
  const router = useRouter();
  const [projects, setProjects] = useState<Project[] | null>(configured ? null : []);
  const [query, setQuery] = useState('');
  const [name, setName] = useState('');
  const [creating, setCreating] = useState(false);
  const [deleting, setDeleting] = useState<{ id: string; busy: boolean } | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad?: boolean } | null>(null);
  const [settings, setSettings] = useState(() => new URLSearchParams(window.location.search).has('settings'));
  const demo = Boolean(profile?.is_public_demo);

  useEffect(() => {
    const old = new URLSearchParams(window.location.search).get('project');  // links from before the Studio was the only screen
    if (old) router.replace(`/studio/${encodeURIComponent(old)}`);
    if (!configured) return;
    let active = true;
    api<Project[]>('projects').then((rows) => active && setProjects(rows)).catch((e: Error) => {
      if (!active) return;
      setProjects([]);
      setNotice({ text: e.message, bad: true });
    });
    return () => { active = false; };
  }, [configured, router]);

  const create = async () => {
    setCreating(true);
    setNotice(null);
    try {
      const project = await post<Project>('projects', { name: name.trim() });
      router.push(`/studio/${project.id}`);
    } catch (e) {
      setNotice({ text: (e as Error).message, bad: true });
      setCreating(false);
    }
  };
  const remove = async (id: string) => {
    setDeleting({ id, busy: true });
    setNotice(null);
    try {
      const done = await api<{ filesRemoved: boolean }>(`projects/${id}`, { method: 'DELETE' });
      setProjects((rows) => rows?.filter((p) => p.id !== id) ?? null);
      setNotice({ text: done.filesRemoved ? 'The project was deleted.' : 'The project was deleted, but some of its files could not be removed.' });
    } catch (e) {
      setNotice({ text: (e as Error).message, bad: true });
    } finally {
      setDeleting(null);
    }
  };
  const close = () => { setSettings(false); window.history.replaceState(null, '', '/'); };
  const shown = projects?.filter((p) => p.name.toLowerCase().includes(query.trim().toLowerCase()));

  return (
    <main className="home">
      <header className="hm-top">
        <span className="brand"><BrandMark />{PRODUCT}</span>
        <span className="topbar-spacer" />
        <button className="subtle-btn" onClick={() => setSettings(true)}><Settings size={15} />Settings</button>
        <ThemeButton />
      </header>
      <section className="hm-body">
        <h1>Your projects</h1>
        {!configured && <p className="hm-notice bad">The server is not set up yet. Open Settings to see what is missing.</p>}
        <form className="hm-new" onSubmit={(e) => { e.preventDefault(); void create(); }}>
          <input aria-label="Name of the new project" placeholder="Name of a new project, for example Gear pump" value={name} maxLength={100} required onChange={(e) => setName(e.target.value)} />
          <button className="primary-btn" disabled={!configured || creating || !name.trim()}><Plus size={15} />{creating ? 'Creating…' : 'Create project'}</button>
        </form>
        {notice && <p className={`hm-notice ${notice.bad ? 'bad' : ''}`} role={notice.bad ? 'alert' : 'status'}>{notice.text}</p>}
        {projects && projects.length > 6 && <label className="hm-search"><Search size={15} /><input aria-label="Find a project" placeholder="Find a project" value={query} onChange={(e) => setQuery(e.target.value)} /></label>}
        {!shown ? <p role="status" className="hm-muted">Loading your projects…</p> : (
          <ul className="hm-list">
            {shown.map((p) => (
              <li key={p.id}>
                <a href={`/studio/${p.id}`} onClick={(e) => { if (e.metaKey || e.ctrlKey || e.shiftKey) return; e.preventDefault(); router.push(`/studio/${p.id}`); }}>
                  <FolderOpen size={18} /><span><strong>{p.name}</strong><small>Changed {new Date(p.updated_at).toLocaleString([], { dateStyle: 'medium', timeStyle: 'short' })}</small></span><ArrowRight size={16} /></a>
                {!demo && <button className="hm-delete" aria-label={`Delete ${p.name}`} title="Delete" disabled={deleting?.busy} onClick={() => setDeleting({ id: p.id, busy: false })}><Trash2 size={15} /></button>}
                {deleting?.id === p.id && (
                  <div className="hm-confirm" role="alert"><p>Delete “{p.name}”? Its designs, chat, versions and files are removed for good. This cannot be undone.</p>
                    <button className="export-btn" disabled={deleting.busy} onClick={() => setDeleting(null)}>Keep it</button>
                    <button className="danger-btn" disabled={deleting.busy} onClick={() => void remove(p.id)}>{deleting.busy ? 'Deleting…' : 'Delete project'}</button></div>
                )}
              </li>
            ))}
          </ul>
        )}
        {projects && !projects.length && configured && !notice?.bad && <p className="hm-muted">No projects yet. Give your first one a name above.</p>}
        {projects && projects.length > 0 && !shown?.length && <p className="hm-muted">No project has that name.</p>}
      </section>
      {settings && <SettingsDialog profile={profile} configured={configured} onClose={close} />}
    </main>
  );
}
