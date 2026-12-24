// Read only by pages that run on the server.

/** The public website is only for the hosted product, which runs on Vercel. A private installation opens at the sign-in page. */
export const publicSite = () => (process.env.FORMA_PUBLIC_SITE || String(process.env.VERCEL === '1')) === 'true';

/** Who sells the product. These come from the server settings, so no personal detail is kept in the public code. */
export const seller = () => ({
  name: process.env.FORMA_LEGAL_NAME ?? '',
  place: process.env.FORMA_LEGAL_PLACE ?? '',
  email: process.env.FORMA_SUPPORT_EMAIL ?? '',
});
