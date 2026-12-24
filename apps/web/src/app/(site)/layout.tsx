import { notFound } from 'next/navigation';
import { connection } from 'next/server';
import { publicSite } from '@/lib/site';

/** These pages belong to the hosted product. A private installation does not have them. */
export default async function SiteLayout({ children }: { children: React.ReactNode }) {
  await connection();  // the settings are read when the page is opened, not when it is built
  if (!publicSite()) notFound();
  return children;
}
