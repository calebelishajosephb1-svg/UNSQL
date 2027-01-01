import { useEffect, useMemo, useState } from "react";
import { docs, type Block } from "@/content/docs";
import { site } from "@/config/site";
import { release } from "@/config/release";
import { Link, useLocation } from "@/lib/router";
import { scrollToId } from "@/lib/scroll";
import { useSite } from "@/lib/store";
import { Install } from "@/components/sections/Install";
import { NpmPanel, ReleasesPanel, SourceInstall } from "@/components/sections/InstallParts";
import { CopyButton, useCopy } from "@/components/terminal/CopyBlock";

function Code({ text, id }: { text: string; id: string }) {
  const state = useCopy();
  return (
    <div className="term my-4">
      <div className="flex items-start justify-between gap-3 px-4 py-2">
        <pre className="m-0 min-w-0 overflow-x-auto whitespace-pre text-[0.8125rem] leading-[1.7] text-soft">
          <code>{text}</code>
        </pre>
        <CopyButton text={text} k={id} state={state} />
      </div>
    </div>
  );
}

function Blocks({ blocks, sid }: { blocks: Block[]; sid: string }) {
  return (
    <>
      {blocks.map((b, i) => {
        switch (b.t) {
          case "p":
            return (
              <p key={i} className="body my-4">
                {b.text}
              </p>
            );
          case "code":
            return <Code key={i} text={b.text} id={`${sid}-${i}`} />;
          case "ul":
            return (
              <ul key={i} className="body my-4 grid list-disc gap-2 pl-6">
                {b.items.map((it) => (
                  <li key={it}>{it}</li>
                ))}
              </ul>
            );
          case "note":
            return (
              <p key={i} className="my-5 max-w-[66ch] border-l border-blue pl-4 text-soft">
                {b.text}
              </p>
            );
          case "table":
            return (
              <div key={i} className="my-5 overflow-x-auto">
                <table className="plain">
                  <thead>
                    <tr>
                      {b.head.map((h) => (
                        <th key={h} scope="col">
                          {h}
                        </th>
                      ))}
                    </tr>
                  </thead>
                  <tbody>
                    {b.rows.map((r, ri) => (
                      <tr key={ri}>
                        {r.map((c, ci) => (
                          <td key={ci} className={ci === 0 ? "text-ink" : "text-soft"}>
                            {ci === 0 && c.startsWith("/") ? <code>{c}</code> : c}
                          </td>
                        ))}
                      </tr>
                    ))}
                  </tbody>
                </table>
              </div>
            );
          case "install":
            return (
              <div key={i} className="my-6 grid gap-6">
                <div>
                  <h3 className="h3 m-0 mb-3">Build from source</h3>
                  <SourceInstall />
                </div>
                <div>
                  <h3 className="h3 m-0 mb-3">npm</h3>
                  <NpmPanel />
                </div>
                <div>
                  <h3 className="h3 m-0 mb-3">Releases</h3>
                  <ReleasesPanel />
                </div>
              </div>
            );
        }
      })}
    </>
  );
}

export function DocsPage() {
  const { path } = useLocation();
  const slug = path.split("/")[2];
  const [q, setQ] = useState("");
  const list = useMemo(() => docs.filter((d) => d.title.toLowerCase().includes(q.trim().toLowerCase())), [q]);
  useEffect(() => {
    if (slug) window.setTimeout(() => scrollToId(slug, true), 60);
  }, [slug]);
  return (
    <div className="wrap pb-24 pt-28">
      <h1 className="h2 m-0">Docs</h1>
      <p className="body mt-3">
        Written from the repository's README and tutorial. The repository is the source of truth if anything differs.
      </p>
      <div className="mt-10 grid gap-10 lg:grid-cols-12">
        <aside className="lg:col-span-3" aria-label="Docs navigation">
          <div className="lg:sticky lg:top-[80px]">
            <label htmlFor="doc-search" className="label block">
              Search headings
            </label>
            <input
              id="doc-search"
              type="search"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="For example: keyboard"
              className="mt-1 min-h-[44px] w-full border border-line bg-bg px-3 font-[inherit] text-ink placeholder:text-muted"
            />
            <nav aria-label="Docs sections" className="mt-3">
              <ul className="m-0 list-none p-0">
                {list.map((d) => (
                  <li key={d.id}>
                    <Link to={`/docs/${d.id}`} className="flex min-h-[44px] items-center border-l border-line pl-3 text-[0.875rem] text-soft hover:border-blue hover:text-ink">
                      {d.title}
                    </Link>
                  </li>
                ))}
                {list.length === 0 && <li className="py-2 text-[0.875rem] text-soft">No heading matches. Clear the search.</li>}
              </ul>
            </nav>
          </div>
        </aside>
        <div className="lg:col-span-9">
          {docs.map((d) => (
            <section key={d.id} id={d.id} aria-labelledby={`${d.id}-h`} className="mb-14 scroll-mt-20" hidden={q.trim() !== "" && !list.includes(d)}>
              <h2 id={`${d.id}-h`} className="text-[1.75rem] font-bold tracking-[-0.03em]">
                {d.title}
              </h2>
              <Blocks blocks={d.blocks} sid={d.id} />
            </section>
          ))}
        </div>
      </div>
    </div>
  );
}

const safety: { id: string; title: string; body: string[] }[] = [
  {
    id: "risk",
    title: "Risk and approval",
    body: [
      "UNSQL asks before actions that your policy marks as needing approval. It does not ask before every statement, and it does not decide for you.",
      "An approval shows the target, the exact SQL, the risk class and the reversal information. Deny starts selected. Esc declines. A destructive request can also require you to type a confirmation token.",
      "The core checks an approval against the step it authorized, so an approval for one statement does not carry over to another.",
    ],
  },
  {
    id: "modes",
    title: "Plan and Build",
    body: [
      "Plan applies a read-only policy. Build can request changes, subject to the database account, your policy and approval requirements.",
      "Switch with /workflow plan, /workflow build, or Tab on an empty composer. Check the policy in the footer before each change. Use Plan when you finish.",
    ],
  },
  {
    id: "audit",
    title: "Audit",
    body: [
      "The audit stream records decisions and observed outcomes, where the engine supports observing them. Read it with /audit, or list sessions with unsql sessions list.",
      "Query text and output can appear in audit files. Treat reports, CSVs and session transcripts as private data and review them before sharing.",
    ],
  },
  {
    id: "limits",
    title: "Limits",
    body: [
      "Client-side policy guards against mistakes. The database account is the real security boundary. Start with a role that can read only the objects you need.",
      "Rollback is not universal. UNSQL offers a reversal where a verified reversal exists. The approval screen shows when it is unavailable, and a committed change may have none. Keep a backup before approving a write.",
      "Bundling a database client is not the same as verifying that engine.",
      "Natural language can send your prompt and schema context to the provider you choose. Never put passwords or provider keys in the composer. Saved server passwords go to the OS credential store, and UNSQL does not import .env files from a project.",
      "Windows binaries are unsigned. Compare any binary you obtain against the published SHA-256 checksums.",
    ],
  },
];

export function SafetyPage() {
  return (
    <div className="wrap pb-24 pt-28">
      <h1 className="h2 m-0 max-w-[18ch]">What UNSQL checks, and what it can't.</h1>
      <div className="mt-12 grid gap-0">
        {safety.map((s) => (
          <section key={s.id} id={s.id} aria-labelledby={`${s.id}-h`} className="grid gap-6 border-t border-line py-10 lg:grid-cols-12">
            <h2 id={`${s.id}-h`} className="h3 text-[1.375rem] lg:col-span-4">
              {s.title}
            </h2>
            <div className="lg:col-span-8">
              {s.body.map((t) => (
                <p key={t} className="body mb-4 mt-0">
                  {t}
                </p>
              ))}
            </div>
          </section>
        ))}
        <section id="report" aria-labelledby="report-h" className="grid gap-6 border-y border-line py-10 lg:grid-cols-12">
          <h2 id="report-h" className="h3 text-[1.375rem] lg:col-span-4">
            Report a vulnerability
          </h2>
          <div className="lg:col-span-8">
            <p className="body mb-4 mt-0">
              The repository does not publish a security policy file that this site could quote. Open the Security tab of the repository to see whether private
              reporting is enabled, and use it if it is.
            </p>
            <p className="body mb-4 mt-0">
              If it is not, open an issue that names the affected area and asks for a private channel. Do not post exploit details, secrets or real data in public.
            </p>
            <a className="btn" href={`${release.repoUrl}/security`} target="_blank" rel="noreferrer">
              Open the repository's Security tab<span className="sr-only"> (opens in a new tab)</span>
            </a>
          </div>
        </section>
      </div>
    </div>
  );
}

export function InstallPage() {
  return <Install page />;
}

export function NotFoundPage() {
  const setPalette = useSite((s) => s.setPalette);
  const { path } = useLocation();
  return (
    <div className="wrap flex min-h-[70svh] flex-col justify-center pb-16 pt-28">
      <h1 className="display mt-3">unknown command</h1>
      <p className="body mt-5">
        <code className="text-ink">{path}</code> is not a page here. Open the command palette, or go back to the start.
      </p>
      <div className="mt-6 flex flex-wrap gap-3">
        <button type="button" className="btn btn-primary" onClick={() => setPalette(true)}>
          Open commands
        </button>
        <Link to="/" className="btn">
          Go home
        </Link>
      </div>
      <p className="label mt-6">{site.name} v{site.version}</p>
    </div>
  );
}
