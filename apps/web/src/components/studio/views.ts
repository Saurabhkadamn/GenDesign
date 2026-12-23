/** Directions to look from, in the part's own axes (Z is up). */
export const VIEWS = {
  iso: { label: 'Iso', from: [0.55, -0.7, 0.5] }, front: { label: 'Front', from: [0, -1, 0] }, right: { label: 'Right', from: [1, 0, 0] },
  // Straight down has no "up", so it leans a very little.
  top: { label: 'Top', from: [0, -0.001, 1] }, fit: { label: 'Fit', from: null },
} satisfies Record<string, { label: string; from: [number, number, number] | null }>;
export type ViewName = keyof typeof VIEWS;
