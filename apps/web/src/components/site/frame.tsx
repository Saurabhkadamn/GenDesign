import Link from 'next/link';
import { PRODUCT } from '@/lib/brand';
import { seller } from '@/lib/site';
import { BrandMark } from '../brand-mark';
import { ThemeButton } from '../theme-button';
import './site.css';

/** The top and bottom of every public page. */
export function SiteFrame({ children }: { children: React.ReactNode }) {
  const { email, name } = seller();
  return (
    <div className="site">
      <header className="si-top">
        <Link className="brand" href="/"><BrandMark />{PRODUCT}</Link>
        <span className="topbar-spacer" />
        <nav aria-label="Website"><Link href="/#work">What it does</Link><Link href="/#prices">Prices</Link></nav>
        <ThemeButton />
        <Link className="export-btn" href="/?signin=yes">Sign in</Link>
      </header>
      <main>{children}</main>
      <footer className="si-foot">
        <span>{name || PRODUCT}</span>
        <nav aria-label="Legal"><Link href="/terms">Terms</Link><Link href="/privacy">Privacy</Link><Link href="/refunds">Refunds</Link>{email && <a href={`mailto:${email}`}>{email}</a>}</nav>
      </footer>
    </div>
  );
}

/** A plain text page. It says so while the seller's details are missing. */
export function LegalPage({ title, date, children }: { title: string; date: string; children: React.ReactNode }) {
  const { name, place, email } = seller();
  return (
    <SiteFrame>
      <article className="si-text">
        {!(name && place && email) && <p className="si-draft" role="note">This page is a draft. It is not in force yet.</p>}
        <h1>{title}</h1>
        <p className="si-muted">Last changed: {date}</p>
        {children}
      </article>
    </SiteFrame>
  );
}
