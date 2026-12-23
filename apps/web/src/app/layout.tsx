import type { Metadata } from 'next';
import { GeistSans } from 'geist/font/sans';
import { GeistMono } from 'geist/font/mono';
import { Analytics } from '@vercel/analytics/next';
import './globals.css';
import './workspace.css';

export const metadata: Metadata = {
  title: 'Forma — A space to engineer',
  description: 'A private, conversational CAD and engineering workspace.',
};
export default function Layout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="en" className={`${GeistSans.variable} ${GeistMono.variable}`}>
      <body>{children}{process.env.VERCEL === '1' && <Analytics />}</body>
    </html>
  );
}
