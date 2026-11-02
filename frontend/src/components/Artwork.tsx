import { Flame } from "lucide-react";
import { useState } from "react";

function hue(text: string): number {
  let hash = 0;
  for (const char of text) hash = (hash * 31 + char.charCodeAt(0)) % 360;
  return hash;
}

interface ArtworkProps {
  src: string | null;
  title: string;
  className?: string;
  /** Empty for decoration, when adjacent text already names the title. */
  alt?: string;
  eager?: boolean;
}

/** Artwork that degrades to a neutral, title-bearing placeholder. */
export function Artwork({ src, title, className = "", alt = "", eager = false }: ArtworkProps) {
  const [failedSrc, setFailedSrc] = useState<string | null>(null);

  if (!src || failedSrc === src) {
    const angle = hue(title);
    return (
      <div
        data-testid="artwork-placeholder"
        className={`flex flex-col items-center justify-center gap-2 p-3 text-center ${className}`}
        style={{
          background: `linear-gradient(155deg, hsl(${angle} 22% 20%), hsl(${(angle + 40) % 360} 18% 9%))`,
        }}
      >
        <Flame aria-hidden className="size-6 text-glow/60" />
        <span className="line-clamp-3 font-display text-sm font-medium text-paper/85">{title}</span>
      </div>
    );
  }

  return (
    <img
      src={src}
      alt={alt}
      loading={eager ? "eager" : "lazy"}
      decoding="async"
      onError={() => setFailedSrc(src)}
      className={`object-cover ${className}`}
    />
  );
}
