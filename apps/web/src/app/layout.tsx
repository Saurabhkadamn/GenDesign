import type { Metadata } from 'next';
import { GeistSans } from 'geist/font/sans';
import { GeistMono } from 'geist/font/mono';
import { Analytics } from '@vercel/analytics/next';
import { PRODUCT, TAGLINE } from '@/lib/brand';
import Script from 'next/script';
import './globals.css';
import './workspace.css';

export const metadata: Metadata = {
  title: PRODUCT,
  description: `${TAGLINE}. 3D design, simulation and files for manufacturing.`,
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" suppressHydrationWarning className={`${GeistSans.variable} ${GeistMono.variable}`}>
      <body>
        {/* Before the first paint, so a dark screen never flashes white. */}
        <Script id="theme" strategy="beforeInteractive">{"try{var t=localStorage.getItem('theme');if(t==='light'||t==='dark')document.documentElement.dataset.theme=t}catch(e){}"}</Script>
        {children}{process.env.VERCEL === '1' && <Analytics />}</body>
    </html>
  );
}
