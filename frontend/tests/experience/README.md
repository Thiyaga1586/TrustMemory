# Frontend experience tests

Run the TypeScript example and memory helpers with `node --test tests/experience/*.test.ts tests/memory/*.test.ts`. Build all entry points with `npm run build`. For the browser smoke test, start the app with real local SQLite memory and verification and local development authentication. Set `TRUSTMEMORY_PREVIEW_URL` if the frontend runs on a different port, and use `node tests/experience/browser-smoke.mjs` with Playwright installed or `PLAYWRIGHT_MODULE` pointing to a bundled Playwright entry module.
