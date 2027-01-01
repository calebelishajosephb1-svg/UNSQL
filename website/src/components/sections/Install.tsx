import { copy } from "@/content/copy";
import { docs } from "@/content/docs";
import { NpmPanel, ReleasesPanel, SourceInstall, TryIt } from "./InstallParts";

export function Install({ page }: { page?: boolean }) {
  const trouble = docs.find((d) => d.id === "troubleshooting")!.blocks.find((b) => b.t === "table");
  const H = page ? "h1" : "h2";
  return (
    <section id="install" data-section="install" aria-labelledby="install-h" className={page ? "pb-24 pt-32" : "border-t border-line py-24 md:py-32"}>
      <div className="wrap">
        <H id="install-h" className="h2 mt-3">
          {copy.install.heading}
        </H>
        <p className="body mt-5">
          Install from npm, fetch a release archive, or build from source.
        </p>
        <div className="mt-10 grid gap-10 lg:grid-cols-12">
          <div className="lg:col-span-7">
            <h3 className="h3 m-0 mb-3">Build from source</h3>
            <SourceInstall />
          </div>
          <div className="space-y-6 lg:col-span-5">
            <div>
              <h3 className="h3 m-0 mb-3">npm</h3>
              <NpmPanel />
            </div>
            <div>
              <h3 className="h3 m-0 mb-3">Releases</h3>
              <ReleasesPanel />
            </div>
          </div>
        </div>
        <div className="mt-14 max-w-[820px]">
          <TryIt />
        </div>
        {page && trouble && trouble.t === "table" && (
          <div className="mt-16">
            <h2 className="h3 m-0 mb-3 text-[1.5rem]">Troubleshooting</h2>
            <div className="overflow-x-auto">
              <table className="plain">
                <thead>
                  <tr>
                    {trouble.head.map((h) => (
                      <th key={h} scope="col">
                        {h}
                      </th>
                    ))}
                  </tr>
                </thead>
                <tbody>
                  {trouble.rows.map((r) => (
                    <tr key={r[0]}>
                      {r.map((c, i) => (
                        <td key={i} className={i === 0 ? "font-bold text-ink" : "text-soft"}>
                          {c}
                        </td>
                      ))}
                    </tr>
                  ))}
                </tbody>
              </table>
            </div>
          </div>
        )}
      </div>
    </section>
  );
}
