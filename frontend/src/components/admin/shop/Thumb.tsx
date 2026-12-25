import { useState } from "react";
import { ImageOff } from "lucide-react";
import { cn } from "../../../lib/cn";

/** A small square picture in an admin shop list: the photo, or a plain
 *  "no picture" box when there's none or it won't load. */
export function Thumb({ src, className }: { src?: string | null; className?: string }) {
  const [broken, setBroken] = useState<string | null>(null);
  if (src && broken !== src) return <img src={src} alt="" loading="lazy" decoding="async" onError={() => setBroken(src)} className={cn("shrink-0 rounded-lg object-cover", className)} />;
  return (
    <span className={cn("flex shrink-0 items-center justify-center rounded-lg bg-gray-100 text-gray-400", className)}>
      <ImageOff className="h-4 w-4" aria-hidden />
    </span>
  );
}
