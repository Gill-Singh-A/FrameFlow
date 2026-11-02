import { Info } from "lucide-react";
import type { Card } from "../api/types";
import { Artwork } from "./Artwork";
import { LinkButton } from "./Button";
import { MyListButton } from "./MyListButton";
import { typeLabel } from "./format";

export function Hero({ item }: { item: Card }) {
  const chips = [typeLabel(item), item.year, ...item.genres.slice(0, 3)].filter(Boolean);
  return (
    <section
      aria-label="Featured"
      className="relative min-h-[70svh] overflow-hidden md:min-h-[80svh]"
    >
      <Artwork
        src={item.backdrop_url}
        title={item.title}
        eager
        className="absolute inset-0 size-full"
      />
      <div className="absolute inset-0 bg-gradient-to-r from-ink via-ink/55 to-transparent" />
      <div className="absolute inset-0 bg-gradient-to-t from-ink via-transparent to-ink/40" />
      <div className="rise relative flex min-h-[70svh] max-w-3xl flex-col justify-end gap-4 px-4 pb-14 md:min-h-[80svh] md:px-10 md:pb-20">
        <h1 className="text-4xl leading-none font-bold tracking-tight text-balance md:text-7xl">
          {item.title}
        </h1>
        <p className="flex flex-wrap items-center gap-x-2.5 gap-y-1 text-sm text-muted">
          {chips.map((chip, index) => (
            <span key={chip} className="flex items-center gap-2.5">
              {index > 0 && <span aria-hidden className="size-1 rounded-full bg-glow" />}
              {chip}
            </span>
          ))}
        </p>
        {item.overview && (
          <p className="line-clamp-3 max-w-2xl text-base leading-relaxed text-paper/85 md:text-lg">
            {item.overview}
          </p>
        )}
        <div className="flex flex-wrap gap-3 pt-1">
          <LinkButton variant="primary" to={`/title/${item.id}`}>
            <Info aria-hidden className="size-4" /> More Info
          </LinkButton>
          <MyListButton id={item.id} inList={item.in_my_list} title={item.title} />
        </div>
      </div>
    </section>
  );
}
