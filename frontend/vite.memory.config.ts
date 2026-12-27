// Production build including the Member 2 pages (Knowledge Explorer, Conflict Review).
// Extends Member 1's vite.config.ts (unchanged) with the Member 2 HTML entries:
//   npx vite build --config vite.memory.config.ts
// `npm run dev` already serves /knowledge.html and /conflicts.html without this file.
import { resolve } from "node:path";
import { defineConfig, mergeConfig } from "vite";
import baseConfig from "./vite.config";

export default mergeConfig(
  baseConfig,
  defineConfig({
    build: {
      rollupOptions: {
        input: {
          main: resolve(__dirname, "index.html"),
          knowledge: resolve(__dirname, "knowledge.html"),
          conflicts: resolve(__dirname, "conflicts.html"),
        },
      },
    },
  }),
);
