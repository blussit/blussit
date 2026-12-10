import { useSyncExternalStore } from "react";

const QUERY = "(min-width: 1024px)";
const subscribe = (onChange: () => void) => {
  const mq = window.matchMedia(QUERY);
  mq.addEventListener("change", onChange);
  return () => mq.removeEventListener("change", onChange);
};

/** True on desktop-width screens (false in the build-time prerender). */
export const useDesktop = () => useSyncExternalStore(subscribe, () => window.matchMedia(QUERY).matches, () => false);
