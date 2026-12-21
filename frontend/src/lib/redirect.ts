const FALLBACK = "/batches";

/**
 * Returns where to go after login. `next` comes from the address bar, so anything that could leave
 * this site is replaced with the batch list.
 */
export function safeNext(next: string | null): string {
  if (!next?.startsWith("/")) return FALLBACK;
  let url: URL;
  try {
    url = new URL(next, window.location.origin);
  } catch {
    return FALLBACK;
  }
  const path = url.pathname + url.search + url.hash;
  const leaves = url.origin !== window.location.origin || path.startsWith("//");
  const isAuthPage = ["/login", "/setup"].includes(url.pathname);
  return leaves || isAuthPage ? FALLBACK : path;
}

export function loginPath(from: { pathname: string; search: string; hash: string }): string {
  const next = from.pathname + from.search + from.hash;
  return next === "/" || next === FALLBACK ? "/login" : `/login?next=${encodeURIComponent(next)}`;
}
