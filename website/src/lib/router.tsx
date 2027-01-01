import { useEffect, useSyncExternalStore, type AnchorHTMLAttributes, type MouseEvent } from "react";
import { scrollToId, scrollToTop } from "./scroll";

const listeners = new Set<() => void>();
const subscribe = (l: () => void) => {
  listeners.add(l);
  window.addEventListener("popstate", l);
  return () => {
    listeners.delete(l);
    window.removeEventListener("popstate", l);
  };
};
const snapshot = () => window.location.pathname + window.location.hash;

export function useLocation() {
  const s = useSyncExternalStore(subscribe, snapshot, () => "/");
  const hashAt = s.indexOf("#");
  return { path: (hashAt >= 0 ? s.slice(0, hashAt) : s).replace(/\/+$/, "") || "/", hash: hashAt >= 0 ? s.slice(hashAt + 1) : "" };
}

export function navigate(to: string) {
  const url = new URL(to, window.location.origin);
  const same = url.pathname === window.location.pathname;
  window.history.pushState({}, "", url.pathname + url.search + url.hash);
  listeners.forEach((l) => l());
  if (same) {
    if (url.hash) scrollToId(url.hash.slice(1));
    else scrollToTop();
  }
}

/** After a route change, scroll to the hash or the top. */
export function useRouteScroll(path: string, hash: string) {
  useEffect(() => {
    if (hash) {
      const t = window.setTimeout(() => scrollToId(hash, true), 60);
      return () => window.clearTimeout(t);
    }
    scrollToTop(true);
  }, [path, hash]);
}

export function Link({ to, onClick, children, ...rest }: AnchorHTMLAttributes<HTMLAnchorElement> & { to: string }) {
  const handle = (e: MouseEvent<HTMLAnchorElement>) => {
    onClick?.(e);
    if (e.defaultPrevented || e.button !== 0 || e.metaKey || e.ctrlKey || e.shiftKey || e.altKey) return;
    e.preventDefault();
    navigate(to);
  };
  return (
    <a href={to} onClick={handle} {...rest}>
      {children}
    </a>
  );
}
