import { useEffect, useState } from "react";

/** Seconds until an instant, counting down. 0 once it has passed. */
export function useSecondsUntil(instant: string): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), 1000);
    return () => clearInterval(timer);
  }, []);
  return Math.max(0, Math.ceil((new Date(instant).getTime() - now) / 1000)) || 0;
}
