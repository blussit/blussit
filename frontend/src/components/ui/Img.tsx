import { useEffect, useLayoutEffect, useRef, useState, type ImgHTMLAttributes } from "react";

const useIsoLayoutEffect = typeof window !== "undefined" ? useLayoutEffect : useEffect;

type Props = ImgHTMLAttributes<HTMLImageElement> & {
  /** Load now instead of when scrolled near — for pictures inside a picker that opens on a tap. */
  eager?: boolean;
};

/**
 * A picture that never shifts the page and never pops in: give it width/height (its box is
 * reserved), put it on a tinted slot (that is the placeholder), and it fades in once loaded.
 * Already-cached pictures show at once. Opacity only.
 */
export function Img({ eager = false, className = "", style, onLoad, onError, ...rest }: Props) {
  const ref = useRef<HTMLImageElement>(null);
  const [ready, setReady] = useState(false);
  useIsoLayoutEffect(() => {
    const el = ref.current;
    if (el?.complete && el.naturalWidth > 0) setReady(true);
  }, [rest.src]);
  return (
    <img
      ref={ref}
      {...rest}
      loading={eager ? "eager" : "lazy"}
      decoding="async"
      onLoad={(e) => {
        setReady(true);
        onLoad?.(e);
      }}
      onError={(e) => {
        setReady(true);
        onError?.(e);
      }}
      // Hidden until loaded; afterwards the caller's own opacity (if any) applies.
      style={ready ? style : { ...style, opacity: 0 }}
      className={`${className} transition-opacity duration-200 motion-reduce:transition-none`}
    />
  );
}
