import { useState } from "react";
import { shotByFile, shots, shotUrl, type Shot as ShotT } from "@/content/screenshots";
import { viewer } from "@/lib/store";

/** The screenshot, untouched. approval.png shows only the terminal region, by CSS. */
export function ShotImage({ shot, eager, detail }: { shot: ShotT; eager?: boolean; detail?: boolean }) {
  const [failed, setFailed] = useState(false);
  const c = shot.crop;
  const src = shotUrl(shot.file);
  if (failed) {
    return (
      <div
        className="flex items-center justify-center border border-dashed border-line p-6 text-center text-[0.8125rem] text-muted"
        style={{ aspectRatio: c ? `${c.w}/${c.h}` : `${shot.w}/${shot.h}` }}
        role="img"
        aria-label={shot.alt}
      >
        <span>
          [MISSING] {shot.file}
          <br />
          Add the original to public/screenshots/.
        </span>
      </div>
    );
  }
  if (c) {
    return (
      <div className="relative overflow-hidden" style={{ aspectRatio: `${c.w}/${c.h}` }}>
        <img
          src={src}
          alt={shot.alt}
          width={shot.w}
          height={shot.h}
          loading={eager ? "eager" : "lazy"}
          decoding="async"
          onError={() => setFailed(true)}
          style={{
            position: "absolute",
            maxWidth: "none",
            width: `${(shot.w / c.w) * 100}%`,
            left: `${(-c.x / c.w) * 100}%`,
            top: `${(-c.y / c.h) * 100}%`,
          }}
        />
      </div>
    );
  }
  return (
    <img
      src={src}
      alt={shot.alt}
      width={shot.w}
      height={shot.h}
      loading={eager ? "eager" : "lazy"}
      decoding="async"
      onError={() => setFailed(true)}
      className={detail ? "h-full w-full object-cover object-left-top md:h-auto md:object-contain" : "block h-auto w-full"}
    />
  );
}

/** A screenshot that opens the full-screen viewer. */
export function ShotButton({ file, eager, className = "", detail }: { file: string; eager?: boolean; className?: string; detail?: boolean }) {
  const shot = shotByFile(file);
  const index = shots.findIndex((s) => s.file === file);
  return (
    <button
      type="button"
      className={`group relative block w-full cursor-zoom-in border border-line bg-bg p-0 text-left ${className}`}
      aria-label={`Open full screen: ${shot.title}`}
      onClick={(e) => viewer.open(index, e.currentTarget)}
    >
      <ShotImage shot={shot} eager={eager} detail={detail} />
      <span className="pointer-events-none absolute bottom-0 right-0 bg-bg px-2 py-1 text-[0.75rem] text-soft">
        [zoom]
      </span>
    </button>
  );
}
