'use client';
import Link from 'next/link';
import { useEffect, useState } from 'react';
import { api } from '@/lib/api';

type Offer = { id: string; name: string; price_usd: number; renews: boolean; projects: number | null; members: number | null; cad_jobs: number | null; storage_mb: number | null; ai_times: number | null };
export type Options = { signups: boolean; google: boolean; public: boolean; plans: Offer[] };

let asked: Promise<Options> | undefined;
/** Asked once for the whole page. A failed request may be tried again. */
const options = () => (asked ??= api<Options>('auth/options').catch((e) => { asked = undefined; throw e; }));
function useOptions() {
  const [value, setValue] = useState<Options | null>(null);
  const [failed, setFailed] = useState(false);
  useEffect(() => {
    let active = true;
    options().then((o) => active && setValue(o), () => active && setFailed(true));
    return () => { active = false; };
  }, []);
  return { value, failed };
}

const number = new Intl.NumberFormat('en');
const count = (n: number | null, one: string, many: string) => (n === null ? `Any number of ${many}` : `${number.format(n)} ${n === 1 ? one : many}`);

export function StartButton() {
  const { value, failed } = useOptions();
  if (value && !value.signups) return <p className="si-start"><span><strong>Opening soon.</strong> If you have an account, <Link href="/?signin=yes">sign in</Link>.</span></p>;
  return <p className="si-start"><Link className="primary-btn" aria-disabled={!value && !failed} href="/?signup=yes">Start free</Link><span>No card needed. It works in your browser.</span></p>;
}

export function Prices() {
  const { value, failed } = useOptions();
  if (failed) return <p role="alert">The prices could not be loaded. Open the page again in a minute.</p>;
  if (!value) return <p role="status">Loading the prices…</p>;
  return (
    <div className="si-plans">
      {value.plans.map((p) => (
        <section key={p.id}>
          <h3>{p.name}</h3>
          <p className="si-price"><strong>${number.format(p.price_usd)}</strong>{p.renews ? ' a month' : ''}</p>
          <ul>
            <li>{count(p.members, 'person', 'people')}</li>
            <li>{count(p.projects, 'project', 'projects')}</li>
            <li>{!p.renews ? 'AI use to try a few designs' : p.ai_times === null ? 'AI use without a limit' : `${number.format(p.ai_times)} times the AI use of the trial, every month`}</li>
            <li>{count(p.cad_jobs, 'CAD step', 'CAD steps')}{p.renews ? ' a month' : ''} (builds, edits, simulations, exports)</li>
            <li>{p.storage_mb === null ? 'Any amount of uploaded files' : `${number.format(p.storage_mb)} MB of uploaded files`}</li>
          </ul>
          {value.signups && <Link className={p.renews ? 'export-btn' : 'primary-btn'} href="/?signup=yes">{p.renews ? 'Start with the trial' : 'Start free'}</Link>}
        </section>
      ))}
    </div>
  );
}
