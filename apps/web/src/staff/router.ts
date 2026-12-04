import { useSyncExternalStore } from 'react'

// A very small path router for the staff pages (no dependency). The kiosk stays at "/" and
// never puts anything in the URL; staff pages live under /staff and carry no patient data in
// the URL either (sessions and appointments are picked on the page, not by path).

const listeners = new Set<() => void>()

function subscribe(listener: () => void): () => void {
  listeners.add(listener)
  window.addEventListener('popstate', listener)
  return () => {
    listeners.delete(listener)
    window.removeEventListener('popstate', listener)
  }
}

export function usePath(): string {
  return useSyncExternalStore(subscribe, () => window.location.pathname)
}

export function navigate(path: string, replace = false): void {
  if (window.location.pathname === path) return
  if (replace) window.history.replaceState(null, '', path)
  else window.history.pushState(null, '', path)
  listeners.forEach((l) => l())
}
