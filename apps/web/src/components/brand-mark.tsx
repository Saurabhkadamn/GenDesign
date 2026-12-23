/** A solid block with one corner cut: a part, not a letter, so it survives a new name. */
export function BrandMark() {
  return (
    <svg className="brand-mark" viewBox="0 0 32 32" aria-hidden>
      <path d="M16 2.5 27.7 9.2v13.6L16 29.5 4.3 22.8V9.2Z" fill="currentColor" />
      <path d="M16 16v13.5L4.3 22.8V9.2Z" fill="#000" opacity=".22" />
      <path d="M16 2.5 27.7 9.2 16 16 4.3 9.2Z" fill="#fff" opacity=".3" />
      <path d="m21.9 12.6 5.8-3.4v6.7Z" fill="var(--select)" />
    </svg>
  );
}
