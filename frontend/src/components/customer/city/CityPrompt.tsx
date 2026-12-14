import { useEffect, useRef, useState } from "react";
import { markCityAsked } from "../../../lib/city";
import { CityPicker } from "./CityPicker";
import { useCity } from "./useCity";

/** A first visit to the front page: "Choose Your City", once. Closing it is an answer too. */
export function CityPrompt({ onDone }: { onDone: () => void }) {
  const { city, ready, served } = useCity();
  const [show, setShow] = useState(false);
  const done = useRef(onDone);
  done.current = onDone; // the page re-renders often; that must not restart the wait
  useEffect(() => {
    // A signed-in customer who already has a city is not asked.
    if (city) return done.current();
    if (!ready || !served.length) return;
    const t = window.setTimeout(() => setShow(true), 900);
    return () => window.clearTimeout(t);
  }, [city, ready, served.length]);
  if (!show) return null;
  const close = () => { markCityAsked(); onDone(); };
  return <CityPicker open onClose={close} onPicked={close} />;
}
