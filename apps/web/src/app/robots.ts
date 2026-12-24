import type { MetadataRoute } from 'next';
import { connection } from 'next/server';
import { publicSite } from '@/lib/site';

export default async function robots(): Promise<MetadataRoute.Robots> {
  await connection();
  return { rules: publicSite() ? { userAgent: '*', allow: '/', disallow: ['/studio/', '/api/'] } : { userAgent: '*', disallow: '/' } };
}
