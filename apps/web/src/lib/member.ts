/** Tells the first page that this computer has an account, so it opens the app and not the website. It holds no personal data. */
export const MEMBER = 'member';
export const remember = (yes: boolean) => {
  document.cookie = `${MEMBER}=${yes ? '1' : ''}; path=/; samesite=lax; max-age=${yes ? 30 * 86400 : 0}`;
};
