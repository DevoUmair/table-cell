import { useEffect, useState } from "react";

/** The time now, renewed every few seconds, so that "10 min" becomes "9 min" by itself. */
export function useNow(seconds = 20): number {
  const [now, setNow] = useState(() => Date.now());
  useEffect(() => {
    const timer = setInterval(() => setNow(Date.now()), seconds * 1000);
    return () => clearInterval(timer);
  }, [seconds]);
  return now;
}
