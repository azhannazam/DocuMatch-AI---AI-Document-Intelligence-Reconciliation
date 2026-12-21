/** Makes matchMedia answer `(width >= Nrem)` queries for a window of this width. */
export function setViewport(width: number): void {
  window.matchMedia = (query: string) => {
    const minimum = /^\(width >= (\d+)rem\)$/.exec(query);
    if (!minimum) throw new Error(`Unsupported media query in tests: ${query}`);
    return {
      matches: width >= Number(minimum[1]) * 16,
      media: query,
      addEventListener: () => {},
      removeEventListener: () => {},
    } as unknown as MediaQueryList;
  };
}
