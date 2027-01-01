import { useMemo, useState } from "react";
import { copy } from "@/content/copy";
import { bundled, databases, db2Candidate, platforms, type Platform } from "@/content/databases";
import { faq } from "@/content/faq";
import { release } from "@/config/release";
import { site } from "@/config/site";
import { useRepo } from "@/lib/hooks";
import { relativeTime } from "@/lib/github";
import { Link } from "@/lib/router";
import { Wordmark } from "../Wordmark";

export function Limits() {
  return (
    <section id="limits" data-section="limits" aria-labelledby="limits-h" className="border-t border-line py-28 md:py-40">
      <div className="wrap">
        <h2 id="limits-h" className="mt-4 max-w-[16ch] text-[clamp(2.25rem,6.4vw,5.5rem)] font-bold leading-[1.02] tracking-[-0.04em]">
          {copy.limits.heading}
        </h2>
        <ul className="m-0 mt-12 grid max-w-[1000px] list-none gap-0 p-0">
          {copy.limits.statements.map((s, i) => (
            <li key={i} className="grid grid-cols-[3ch_1fr] gap-4 border-t border-line py-5 text-[clamp(1.0625rem,1.5vw,1.375rem)] text-soft">
              <span className="text-muted">{String(i + 1).padStart(2, "0")}</span>
              <span>{s}</span>
            </li>
          ))}
        </ul>
        <p className="mt-8">
          <Link to="/safety" className="link">
            {copy.limits.link}
          </Link>
        </p>
      </div>
    </section>
  );
}

export function Databases() {
  const [q, setQ] = useState("");
  const [sel, setSel] = useState("Oracle");
  const [plat, setPlat] = useState<Platform>("win-x64");
  const list = useMemo(() => databases.filter((d) => d.name.toLowerCase().includes(q.trim().toLowerCase())), [q]);
  const d = databases.find((x) => x.name === sel) ?? databases[0];

  const status = (name: string) => {
    if (bundled[plat].includes(name)) return { tag: "[bundled]", cls: "tag-mint" };
    if (name === "Db2" && db2Candidate.includes(plat)) return { tag: "[candidate]", cls: "tag-amber" };
    return { tag: "[not bundled]", cls: "tag-muted" };
  };
  const st = status(d.name);

  return (
    <section id="databases" data-section="databases" aria-labelledby="db-h" className="border-t border-line py-24 md:py-32">
      <div className="wrap">
        <h2 id="db-h" className="h2 m-0 max-w-[20ch]">
          {copy.databases.heading}
        </h2>
        <p className="body mt-5">{copy.databases.intro}</p>

        <div role="tablist" aria-label="Platform" className="mt-8 flex flex-wrap gap-2">
          {platforms.map((p) => (
            <button
              key={p.id}
              role="tab"
              type="button"
              aria-selected={plat === p.id}
              onClick={() => setPlat(p.id)}
              className={`min-h-[44px] border px-3 font-[inherit] text-[0.8125rem] ${plat === p.id ? "border-blue bg-blue text-on-accent" : "border-line bg-transparent text-soft hover:border-blue"}`}
            >
              {p.label}
            </button>
          ))}
        </div>

        <div className="mt-6 grid gap-8 lg:grid-cols-12">
          <div className="lg:col-span-5">
            <label htmlFor="db-filter" className="label block">
              Filter
            </label>
            <input
              id="db-filter"
              value={q}
              onChange={(e) => setQ(e.target.value)}
              placeholder="Type a database name"
              className="mt-1 min-h-[44px] w-full border border-line bg-bg px-3 font-[inherit] text-ink placeholder:text-muted"
            />
            <ul className="m-0 mt-3 list-none border border-line p-0" aria-label="Databases">
              {list.map((x) => {
                const s = status(x.name);
                return (
                  <li key={x.name} className="border-b border-line last:border-b-0">
                    <button
                      type="button"
                      aria-pressed={sel === x.name}
                      onClick={() => setSel(x.name)}
                      className={`flex min-h-[48px] w-full items-center justify-between gap-3 border-0 px-3 text-left font-[inherit] ${sel === x.name ? "bg-[var(--color-panel)] text-ink" : "bg-transparent text-soft hover:text-ink"}`}
                    >
                      <span>
                        <span aria-hidden="true">{sel === x.name ? "> " : "  "}</span>
                        {x.name}
                      </span>
                      <span className={`tag ${s.cls}`}>{s.tag}</span>
                    </button>
                  </li>
                );
              })}
              {list.length === 0 && <li className="p-3 text-soft">No database matches. Clear the filter.</li>}
            </ul>
          </div>
          <div className="lg:col-span-7">
            <div className="term p-5" aria-live="polite">
              <p className="m-0 flex flex-wrap items-baseline gap-3">
                <span className="text-[1.5rem] font-bold">{d.name}</span>
                <span className={`tag ${st.cls}`}>
                  {st.tag} on {platforms.find((p) => p.id === plat)!.label}
                </span>
              </p>
              <p className="mt-3 text-soft">{d.note}</p>
              {d.prerequisite && (
                <p className="m-0 mt-3 text-[0.875rem]">
                  <span className="tag tag-amber">[prerequisite]</span> <span className="text-soft">{d.prerequisite}</span>
                </p>
              )}
              <hr className="rule my-5" />
              <p className="m-0 text-[0.8125rem] text-muted">
                Bundled on {platforms.find((p) => p.id === plat)!.label}: {bundled[plat].join(", ")}.
              </p>
            </div>
            <p className="mt-4 text-[0.875rem] text-soft">{copy.databases.caveat}</p>
            <p className="mt-1 text-[0.875rem] text-soft">{copy.databases.oracle}</p>
          </div>
        </div>
      </div>
    </section>
  );
}

export function Repo() {
  const repo = useRepo();
  const items: { k: string; v: string }[] = [];
  if (repo?.pushedAt) items.push({ k: "Last push", v: relativeTime(repo.pushedAt) });
  if (repo?.commit) items.push({ k: "Latest commit", v: repo.commit });
  if (repo?.stars !== undefined) items.push({ k: "Stars", v: String(repo.stars) });
  if (repo?.openIssues !== undefined) items.push({ k: "Open issues and PRs", v: String(repo.openIssues) });
  items.push({ k: "Licence", v: site.license });
  return (
    <section id="repo" data-section="repo" aria-labelledby="repo-h" className="border-t border-line py-20">
      <div className="wrap">
        <div className="flex flex-wrap items-end justify-between gap-4">
          <div>
            <h2 id="repo-h" className="h3 mt-2 text-[1.5rem]">
              {copy.repo.heading}
            </h2>
          </div>
          <a className="btn" href={release.repoUrl} target="_blank" rel="noreferrer">
            View on GitHub<span className="sr-only"> (opens in a new tab)</span>
          </a>
        </div>
        <dl className="m-0 mt-8 grid gap-px border border-line bg-line sm:grid-cols-2 lg:grid-cols-5">
          {items.map((i) => (
            <div key={i.k} className="bg-bg p-4">
              <dt className="label">{i.k}</dt>
              <dd className="m-0 mt-1 break-words text-[0.9375rem] text-ink">{i.v}</dd>
            </div>
          ))}
        </dl>
        <p className="label mt-3">Live from the public GitHub API. Items that fail to load are left out.</p>
      </div>
    </section>
  );
}

export function Faq() {
  return (
    <section id="faq" data-section="faq" aria-labelledby="faq-h" className="border-t border-line py-24">
      <div className="wrap grid gap-10 lg:grid-cols-12">
        <div className="lg:col-span-4">
          <h2 id="faq-h" className="h2 m-0">
            {copy.faq.heading}
          </h2>
        </div>
        <div className="lg:col-span-8">
          {faq.map((f) => (
            <details key={f.q} className="border-t border-line py-1 last:border-b">
              <summary className="flex min-h-[52px] items-center py-2 text-[1.0625rem] font-bold">{f.q}</summary>
              <p className="body m-0 pb-5 pl-[2ch]">{f.a}</p>
            </details>
          ))}
        </div>
      </div>
    </section>
  );
}

export function Footer() {
  return (
    <footer className="mt-10 border-t border-line pb-16 pt-16">
      <div className="wrap">
        <div className="text-blue">
          <Wordmark className="h-auto w-full" title="UNSQL" />
        </div>
        <div className="mt-10 grid gap-8 text-[0.875rem] md:grid-cols-12">
          <p className="m-0 max-w-[50ch] text-soft md:col-span-5">
            A model proposes the SQL. Deterministic code decides what runs. Version {site.version}, {site.license} licence. {site.screenshotsNote}
          </p>
          <nav aria-label="Footer" className="md:col-span-7">
            <ul className="m-0 flex list-none flex-wrap gap-x-6 gap-y-1 p-0 md:justify-end">
              {[
                ["/docs", "Docs"],
                ["/safety", "Safety"],
                ["/install", "Install"],
              ].map(([to, l]) => (
                <li key={to}>
                  <Link to={to} className="flex min-h-[44px] items-center text-soft hover:text-ink">
                    {l}
                  </Link>
                </li>
              ))}
              <li>
                <a href={site.repoUrl} target="_blank" rel="noreferrer" className="flex min-h-[44px] items-center text-soft hover:text-ink">
                  GitHub<span className="sr-only"> (opens in a new tab)</span>
                </a>
              </li>
              <li>
                <a href={site.licenseUrl} target="_blank" rel="noreferrer" className="flex min-h-[44px] items-center text-soft hover:text-ink">
                  MIT licence<span className="sr-only"> (opens in a new tab)</span>
                </a>
              </li>
            </ul>
          </nav>
        </div>
      </div>
    </footer>
  );
}
