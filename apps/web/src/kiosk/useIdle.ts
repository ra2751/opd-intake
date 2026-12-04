import { useCallback, useEffect, useRef, useState } from 'react'

// Shared-device privacy: after `warnAfterMs` with no touch, key or typing, ask "Are you still
// there?"; if nobody answers within `resetAfterMs`, call onReset (which clears the screen and
// memory). Paused while `enabled` is false (the welcome screen, or while waiting for the API).

export const IDLE_WARN_MS = 60_000
export const IDLE_RESET_MS = 20_000
const ACTIVITY = ['pointerdown', 'keydown', 'input', 'touchstart', 'wheel'] as const

export interface IdleState {
  warning: boolean
  secondsLeft: number
  stillHere: () => void
}

export function useIdle(
  enabled: boolean,
  onReset: () => void,
  warnAfterMs: number = IDLE_WARN_MS,
  resetAfterMs: number = IDLE_RESET_MS,
): IdleState {
  const [warning, setWarning] = useState(false)
  const [secondsLeft, setSecondsLeft] = useState(Math.ceil(resetAfterMs / 1000))
  const warnTimer = useRef<number | undefined>(undefined)
  const tick = useRef<number | undefined>(undefined)
  const warningRef = useRef(false)
  const resetRef = useRef(onReset)
  useEffect(() => {
    resetRef.current = onReset
  }, [onReset])

  const clearTimers = useCallback(() => {
    window.clearTimeout(warnTimer.current)
    window.clearInterval(tick.current)
    warningRef.current = false
  }, [])

  // Starts the quiet period. Sets state only from timer callbacks, never synchronously.
  const arm = useCallback(() => {
    clearTimers()
    warnTimer.current = window.setTimeout(() => {
      const deadline = Date.now() + resetAfterMs
      warningRef.current = true
      setWarning(true)
      setSecondsLeft(Math.ceil(resetAfterMs / 1000))
      tick.current = window.setInterval(() => {
        const left = Math.max(0, Math.ceil((deadline - Date.now()) / 1000))
        setSecondsLeft(left)
        if (left === 0) {
          clearTimers()
          setWarning(false)
          resetRef.current()
        }
      }, 250)
    }, warnAfterMs)
  }, [clearTimers, resetAfterMs, warnAfterMs])

  useEffect(() => {
    if (!enabled) {
      clearTimers()
      return
    }
    arm()
    // Activity restarts the quiet period, except while the warning shows: then only the
    // "I'm here" button keeps the session (a stray touch on the overlay does not).
    const onActivity = () => {
      if (!warningRef.current) arm()
    }
    ACTIVITY.forEach((e) => window.addEventListener(e, onActivity, { passive: true }))
    return () => {
      clearTimers()
      ACTIVITY.forEach((e) => window.removeEventListener(e, onActivity))
    }
  }, [enabled, arm, clearTimers])

  const stillHere = useCallback(() => {
    setWarning(false)
    if (enabled) arm()
  }, [arm, enabled])

  return { warning: enabled && warning, secondsLeft, stillHere }
}
