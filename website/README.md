# UNSQL website

Vite + React + TypeScript. Deploys on Vercel as is (`vercel.json` sets rewrites and security headers).

    npm ci
    npm run dev
    npm run typecheck && npm run lint && npm test && npm run build

- npm and releases placeholders: `src/config/release.ts`
- Screenshots: `public/screenshots/`
- Themes: `src/index.css` (tokens) and `src/lib/theme.ts`
