// Runs before `npm run build`. Fails the build when npm is "live" with a placeholder package name.
// Also writes public/robots.txt and, when SITE_URL is set, public/sitemap.xml.
import { readFileSync, writeFileSync, mkdirSync } from "node:fs";

const src = readFileSync(new URL("../src/config/release.ts", import.meta.url), "utf8");
const status = /npm:\s*\{\s*status:\s*"([^"]+)"/.exec(src)?.[1];
const pkg = /packageName:\s*"([^"]*)"/.exec(src)?.[1] ?? "";
if (status === "live" && pkg.includes("<")) {
  console.error("config/release.ts: npm.status is 'live' but packageName still contains '<'. Set the real package name.");
  process.exit(1);
}
mkdirSync(new URL("../public", import.meta.url), { recursive: true });
const site = (process.env.SITE_URL || "").replace(/\/$/, "");
writeFileSync(
  new URL("../public/robots.txt", import.meta.url),
  `User-agent: *\nAllow: /\n${site ? `Sitemap: ${site}/sitemap.xml\n` : ""}`,
);
if (site) {
  const urls = ["/", "/docs", "/safety", "/install"].map((p) => `  <url><loc>${site}${p}</loc></url>`).join("\n");
  writeFileSync(
    new URL("../public/sitemap.xml", import.meta.url),
    `<?xml version="1.0" encoding="UTF-8"?>\n<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n${urls}\n</urlset>\n`,
  );
}
console.log(`release check ok (npm: ${status}, package: ${pkg})`);
