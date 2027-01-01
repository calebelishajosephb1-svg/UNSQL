import { useState } from "react";
import { release } from "@/config/release";
import { copy } from "@/content/copy";
import { quickStart } from "@/content/scenarios";
import { useRepo } from "@/lib/hooks";
import { npmView, releasesView } from "@/lib/releaseView";
import { CopyBlock, CopyButton, useCopy } from "../terminal/CopyBlock";

type OS = "windows" | "macos" | "linux";

function detectOS(): OS {
  const ua = navigator.userAgent;
  if (/Windows/i.test(ua)) return "windows";
  if (/Mac/i.test(ua) && !/iPhone|iPad/i.test(ua)) return "macos";
  return "linux";
}

const CLONE = `git clone ${release.repoUrl}`;
const SOURCE: Record<"windows" | "unix", string[]> = {
  windows: [CLONE, "cd UNSQL", ".\\scripts\\install-powershell.ps1", "unsql"],
  unix: [
    CLONE,
    "cd UNSQL",
    "uv sync --locked --extra keyring",
    "go -C clients/tui build -o ../../.venv/bin/unsql-tui .",
    "uv run --no-sync unsql",
  ],
};

export function SourceInstall() {
  const [os, setOs] = useState<OS>(() => detectOS());
  const lines = os === "windows" ? SOURCE.windows : SOURCE.unix;
  return (
    <div>
      <div role="tablist" aria-label="Operating system" className="flex border border-line">
        {(
          [
            ["windows", "Windows"],
            ["macos", "macOS"],
            ["linux", "Linux"],
          ] as const
        ).map(([id, label]) => (
          <button
            key={id}
            role="tab"
            id={`os-${id}`}
            aria-selected={os === id}
            aria-controls="os-panel"
            tabIndex={os === id ? 0 : -1}
            type="button"
            onClick={() => setOs(id)}
            onKeyDown={(e) => {
              const order: OS[] = ["windows", "macos", "linux"];
              const i = order.indexOf(os);
              if (e.key === "ArrowRight") setOs(order[(i + 1) % 3]);
              if (e.key === "ArrowLeft") setOs(order[(i + 2) % 3]);
            }}
            className={`min-h-[44px] flex-1 border-0 font-[inherit] text-[0.875rem] ${os === id ? "bg-blue text-on-accent" : "bg-transparent text-soft hover:text-ink"}`}
          >
            {label}
          </button>
        ))}
      </div>
      <div id="os-panel" role="tabpanel" aria-labelledby={`os-${os}`} className="mt-3">
        <p className="label m-0 mb-2">{os === "windows" ? "PowerShell" : "Terminal"}. Detected from your browser. Switch if it is wrong.</p>
        <CopyBlock lines={lines} id={`src-${os === "windows" ? "w" : "u"}`} />
        <p className="m-0 mt-3 text-[0.875rem] text-soft">{copy.install.sourceNeeds}</p>
      </div>
    </div>
  );
}

export function NpmPanel() {
  const v = npmView(release);
  const state = useCopy();
  if (v.status === "coming-soon") {
    return (
      <div className="term" aria-label="npm package">
        <div className="term-bar">
          <span>npm package</span>
          <span className="tag tag-amber">[coming soon]</span>
        </div>
        <div className="flex items-center justify-between gap-3 px-4 py-3">
          <code className="min-w-0 overflow-x-auto whitespace-pre text-[0.8125rem] text-muted">{v.display}</code>
          <CopyButton text="" k="npm" state={state} disabled />
        </div>
        <p className="m-0 border-t border-line px-4 py-2 text-[0.8125rem] text-soft">
          The npm package is not published yet. Build from source.
        </p>
      </div>
    );
  }
  return (
    <div className="term" aria-label="npm package">
      <div className="term-bar">
        <span>npm package</span>
        <span className="tag tag-mint">[live]</span>
      </div>
      <ul className="m-0 list-none p-0">
        {v.commands.map((c, i) => (
          <li key={c.label} className="flex items-center justify-between gap-3 border-b border-line px-4 py-1">
            <span className="min-w-0">
              <span className="block text-[0.75rem] text-muted">{c.label}</span>
              <code className="block overflow-x-auto whitespace-pre text-[0.8125rem] text-ink">{c.text}</code>
            </span>
            <CopyButton text={c.text} k={`npm-${i}`} state={state} />
          </li>
        ))}
      </ul>
      <p className="m-0 px-4 py-2 text-[0.8125rem] text-soft">{v.nodeNote}</p>
    </div>
  );
}

const fmtSize = (n: number) => (n > 1048576 ? `${(n / 1048576).toFixed(1)} MB` : `${Math.max(1, Math.round(n / 1024))} KB`);

export function ReleasesPanel() {
  const repo = useRepo();
  const v = releasesView(release, repo ? repo.release : undefined);
  const loading = release.releases.status === "auto" && repo === undefined;
  return (
    <div className="term" aria-label="Binary releases">
      <div className="term-bar">
        <span>binary releases</span>
        {v.kind === "latest" && <span className="tag tag-mint">[{v.release.tag}]</span>}
        {v.kind === "coming-soon" && !loading && <span className="tag tag-amber">[coming soon]</span>}
      </div>
      <div className="px-4 py-3 text-[0.875rem]">
        {loading && <p className="m-0 text-muted">Checking GitHub for a release…</p>}
        {!loading && v.kind === "coming-soon" && <p className="m-0 text-soft">{v.text}</p>}
        {!loading && v.kind === "unavailable" && (
          <p className="m-0 text-soft">
            Release information could not be loaded.{" "}
            <a className="link" href={v.url} target="_blank" rel="noreferrer">
              Check the releases page on GitHub
            </a>
            .
          </p>
        )}
        {!loading && v.kind === "live" && (
          <p className="m-0 text-soft">
            <a className="link" href={v.url} target="_blank" rel="noreferrer">
              Open releases on GitHub
            </a>
          </p>
        )}
        {!loading && v.kind === "latest" && (
          <div>
            <p className="m-0 text-soft">
              Latest: <a className="link" href={v.release.url} target="_blank" rel="noreferrer">{v.release.tag}</a>, published{" "}
              {new Date(v.release.date).toISOString().slice(0, 10)}.
            </p>
            {v.release.assets.length > 0 && (
              <ul className="m-0 mt-2 list-none p-0 text-[0.8125rem]">
                {v.release.assets.map((a) => (
                  <li key={a.url}>
                    <a className="link" href={a.url} rel="noreferrer">
                      {a.name}
                    </a>{" "}
                    <span className="text-muted">{fmtSize(a.size)}</span>
                  </li>
                ))}
              </ul>
            )}
          </div>
        )}
      </div>
    </div>
  );
}

export function TryIt() {
  const state = useCopy();
  return (
    <div>
      <h3 className="h3 m-0">{copy.install.tryHeading}</h3>
      <p className="m-0 mt-1 text-[0.875rem] text-soft">{copy.install.tryIntro}</p>
      <div className="term mt-3">
        <pre className="m-0 overflow-x-auto px-4 py-3 text-[0.8125rem] leading-[1.7] text-soft">
          <code>{quickStart.sql.join("\n")}</code>
        </pre>
        <div className="flex items-center justify-between gap-3 border-t border-line px-4 py-2">
          <span className="text-[0.8125rem] text-mint">{quickStart.expected}</span>
          <CopyButton text={quickStart.sql.join("\n")} k="try" state={state} label="Copy SQL" />
        </div>
      </div>
    </div>
  );
}
