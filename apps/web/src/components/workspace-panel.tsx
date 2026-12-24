'use client';
import { useEffect, useState } from 'react';
import { api, post } from '@/lib/api';

export type Plan = {
  id: string; name: string; price_usd: number; renews: boolean; ai_usd: number | null; cad_jobs: number | null; projects: number | null;
  members: number | null; storage_mb: number | null; product_id: string | null; for_sale: boolean; sort: number;
};
export type Pack = { id: string; name: string; price_usd: number; ai_usd: number; product_id: string | null; for_sale: boolean };
export type Used = { aiUsd: number; extraAiUsd: number; cadJobs: number; projects: number; members: number; storageMb: number };
type Workspace = {
  id: string; name: string; active: boolean; role: 'owner' | 'member'; plan: Plan; used: Used; offers: Plan[]; packs: Pack[];
  payment: 'active' | 'ending' | 'past_due' | null; paidUntil: string | null;
  members: { id: string; name: string; email: string; role: string }[]; invites: { id: string; email: string; expiresAt: string }[];
};

const date = (value: string | null) => (value ? new Date(value).toLocaleDateString() : 'the next payment day');
const number = new Intl.NumberFormat('en');
export const percent = (used: number, most: number) => (most > 0 ? Math.min(100, Math.round((100 * used) / most)) : 100);

function Meter({ name, used, most, text }: { name: string; used: number; most: number | null; text?: string }) {
  const part = most === null ? 0 : percent(used, most);
  return (
    <div className="ws-meter">
      <span>{name}</span><span>{text ?? (most === null ? `${number.format(used)}, no limit` : `${number.format(used)} of ${number.format(most)}`)}</span>
      {most !== null && <div role="progressbar" aria-label={name} aria-valuenow={part} aria-valuemin={0} aria-valuemax={100}><i className={part >= 90 ? 'full' : ''} style={{ width: `${part}%` }} /></div>}
    </div>
  );
}

/** The person's workspace: plan, use, people and invitations. */
export function WorkspacePanel({ self }: { self?: string }) {
  const [ws, setWs] = useState<Workspace | null>(null);
  const [notice, setNotice] = useState<{ text: string; bad?: boolean } | null>(null);
  const [link, setLink] = useState('');
  const [removing, setRemoving] = useState('');
  const [busy, setBusy] = useState(false);
  useEffect(() => {
    let active = true;
    const paid = new URLSearchParams(window.location.search).get('paid');
    void (async () => {
      try {
        const first = await api<Workspace>('workspace');
        if (active) setWs(first);
        if (!paid || first.role !== 'owner') return;
        window.history.replaceState(null, '', '/?settings=plan');
        setNotice({ text: 'Thank you. Your payment is being confirmed…' });
        for (let i = 0; active && i < 6; i += 1) {  // the payment company needs a few seconds
          await post('workspace/payment/refresh', {});
          const now = await api<Workspace>('workspace');
          if (paid === 'plan' ? now.payment : now.used.extraAiUsd !== first.used.extraAiUsd) {
            if (active) { setWs(now); setNotice({ text: 'Thank you. Your payment was received.' }); }
            return;
          }
          await new Promise((done) => setTimeout(done, 2000));
        }
        // The message from the payment company may have been faster than this page.
        if (active) setNotice({ text: paid === 'pack' && first.used.extraAiUsd > 0 ? 'Thank you. Your extra AI use is shown below.' : 'The payment is not confirmed yet. This page will show it when it is; it can take a few minutes.' });
      } catch (e) { if (active) setNotice({ text: (e as Error).message, bad: true }); }
    })();
    return () => { active = false; };
  }, []);
  const act = async (work: () => Promise<unknown>, text: string) => {
    setBusy(true);
    setNotice(null);
    try {
      await work();
      setWs(await api<Workspace>('workspace'));
      setNotice({ text });
    } catch (e) { setNotice({ text: (e as Error).message, bad: true }); } finally { setBusy(false); }
  };
  /** Opens a page of the payment company. */
  const open = async (path: string, data: object) => {
    setBusy(true);
    setNotice(null);
    try { window.location.assign((await post<{ url: string }>(path, data)).url); } catch (e) { setNotice({ text: (e as Error).message, bad: true }); setBusy(false); }
  };
  const status = notice && <p className={`hm-notice ${notice.bad ? 'bad' : ''}`} role={notice.bad ? 'alert' : 'status'}>{notice.text}</p>;
  if (!ws) return <div className="ws">{status ?? <p className="muted-copy">Loading your workspace…</p>}</div>;
  const { plan, used } = ws, owner = ws.role === 'owner';
  return (
    <div className="ws">
      {owner ? (
        <form className="ws-row" onSubmit={(e) => { e.preventDefault(); const name = new FormData(e.currentTarget).get('name'); void act(() => post('workspace', { name }), 'The name was saved.'); }}>
          <input name="name" aria-label="Workspace name" defaultValue={ws.name} maxLength={80} required /><button className="export-btn" disabled={busy}>Save name</button>
        </form>
      ) : <h3>{ws.name}</h3>}
      {status}
      <section>
        <h3>Plan: {plan.name}</h3>
        {ws.payment === 'past_due' && <p className="hm-notice bad" role="alert">The last payment failed, so the AI is stopped. {owner ? 'Update your card to continue.' : 'The owner of the workspace can update the card.'}</p>}
        <p className="muted-copy">{plan.id === 'ended' ? 'Your plan has ended. You can still open and export your designs, or choose a plan below.'
          : !plan.renews ? 'The trial has no end date. Its limits are for the whole trial, not for each month.'
            : ws.payment === 'ending' ? `Your plan is cancelled. It works until ${date(ws.paidUntil)}.`
              : ws.payment === 'active' ? `Renews on ${date(ws.paidUntil)}. Use is counted from each payment day.` : 'Use is counted from the first day of each month (UTC).'}</p>
        {owner && ws.payment && <button style={{ justifySelf: 'start' }} className={ws.payment === 'past_due' ? 'primary-btn' : 'export-btn'} disabled={busy} onClick={() => void open('workspace/payment', {})}>{ws.payment === 'past_due' ? 'Update the card' : 'Card, invoices, change or cancel'}</button>}
        {plan.id !== 'ended' && <Meter name="AI use" used={used.aiUsd} most={plan.ai_usd} text={plan.ai_usd === null ? 'No limit' : `${percent(used.aiUsd, plan.ai_usd)}% used`} />}
        {used.extraAiUsd > 0 && <p className="muted-copy">Extra AI use left: {plan.ai_usd ? `about ${Math.max(1, Math.round((100 * used.extraAiUsd) / plan.ai_usd))}% of one month of your plan` : 'yes'}. It is used after the plan&apos;s own AI use, and does not expire.</p>}
        <Meter name="CAD work (builds, edits, simulations, exports)" used={used.cadJobs} most={plan.cad_jobs} />
        {plan.id !== 'ended' && <Meter name="Projects" used={used.projects} most={plan.projects} />}
        {plan.id !== 'ended' && <Meter name="Uploaded files, MB" used={used.storageMb} most={plan.storage_mb} />}
      </section>
      {ws.offers.some((o) => o.id !== plan.id) && plan.id !== 'internal' && (
        <section>
          <h3>Other plans</h3>
          {ws.offers.filter((o) => o.id !== plan.id).map((o) => (
            <div className="ws-row" key={o.id}>
              <span><strong>{o.name}, ${number.format(o.price_usd)} a month</strong>
                <small>{[o.members === null ? 'any number of people' : `${o.members} ${o.members === 1 ? 'person' : 'people'}`, o.projects === null ? 'any number of projects' : `${number.format(o.projects)} projects`,
                  plan.ai_usd && o.ai_usd ? `${number.format(Math.round(o.ai_usd / plan.ai_usd))} times the AI use of your plan` : ''].filter(Boolean).join(', ')}</small></span>
              {!o.product_id ? <small>Not on sale yet</small> : !owner ? <small>The owner can buy this</small>
                : <button className={ws.payment ? 'export-btn' : 'primary-btn'} disabled={busy} onClick={() => void open('workspace/checkout', { kind: 'plan', id: o.id })}>{ws.payment ? 'Change' : 'Buy'}</button>}
            </div>
          ))}
        </section>
      )}
      {plan.renews && plan.id !== 'internal' && ws.packs.some((k) => k.product_id) && (
        <section>
          <h3>More AI use</h3>
          {ws.packs.filter((k) => k.product_id).map((k) => (
            <div className="ws-row" key={k.id}>
              <span><strong>{k.name}, ${number.format(k.price_usd)} once</strong><small>{plan.ai_usd ? `${Math.round((100 * k.ai_usd) / plan.ai_usd)}% of one month of your plan. ` : ''}It stays until you use it.</small></span>
              {owner ? <button className="export-btn" disabled={busy} onClick={() => void open('workspace/checkout', { kind: 'pack', id: k.id })}>Buy</button> : <small>The owner can buy this</small>}
            </div>
          ))}
        </section>
      )}
      <section>
        <h3>People ({used.members}{plan.members === null ? '' : ` of ${plan.members}`})</h3>
        {ws.members.map((m) => (
          <div className="ws-row" key={m.id}>
            <span><strong>{m.name}</strong><small>{m.email}{m.role === 'owner' ? ', owner' : ''}</small></span>
            {owner && m.role !== 'owner' && m.id !== self && (removing === m.id
              ? <><button className="export-btn" onClick={() => setRemoving('')}>Keep</button><button className="danger-btn" disabled={busy} onClick={() => { setRemoving(''); void act(() => api(`workspace/members/${m.id}`, { method: 'DELETE' }), `${m.name} no longer has access. Their projects stay here.`); }}>Remove</button></>
              : <button className="subtle-btn" onClick={() => setRemoving(m.id)}>Remove</button>)}
          </div>
        ))}
        {ws.invites.map((i) => (
          <div className="ws-row" key={i.id}>
            <span><strong>{i.email}</strong><small>Invited, until {new Date(i.expiresAt).toLocaleDateString()}</small></span>
            <button className="subtle-btn" disabled={busy} onClick={() => { setLink(''); void act(() => api(`workspace/invites/${i.id}`, { method: 'DELETE' }), 'The invitation was cancelled.'); }}>Cancel</button>
          </div>
        ))}
        {owner && (plan.members !== null && ws.members.length + ws.invites.length >= plan.members ? <p className="muted-copy">This plan has no room for another person.</p> : (
          <form className="ws-row" onSubmit={(e) => {
            e.preventDefault();
            const form = e.currentTarget, email = new FormData(form).get('email');
            void act(async () => { setLink(''); setLink((await post<{ link: string }>('workspace/invites', { email })).link); form.reset(); }, 'The invitation is ready. Send this link to the person yourself. It is shown only now and works for 7 days.');
          }}>
            <input name="email" type="email" aria-label="Email address of the new person" placeholder="colleague@company.com" required maxLength={254} /><button className="export-btn" disabled={busy}>Invite</button>
          </form>
        ))}
        {link && <div className="ws-row"><input readOnly aria-label="Invitation link" value={link} onFocus={(e) => e.target.select()} /><button className="export-btn" onClick={() => void navigator.clipboard.writeText(link).then(() => setNotice({ text: 'The link was copied.' })).catch(() => setNotice({ text: 'Copy the link by hand.', bad: true }))}>Copy</button></div>}
      </section>
    </div>
  );
}
