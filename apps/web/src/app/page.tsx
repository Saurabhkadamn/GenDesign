import { cookies } from 'next/headers';
import { App } from '@/components/app';
import { Landing } from '@/components/site/landing';
import { MEMBER } from '@/lib/member';
import { publicSite } from '@/lib/site';

/** Visitors see the website. People who have signed in on this computer, or follow a link with a task, see the app. */
export default async function Page({ searchParams }: { searchParams: Promise<Record<string, string | string[] | undefined>> }) {
  const task = Object.keys(await searchParams).some((key) => ['signin', 'signup', 'invite', 'settings', 'project', 'paid'].includes(key));
  return publicSite() && !task && !(await cookies()).has(MEMBER) ? <Landing /> : <App />;
}
