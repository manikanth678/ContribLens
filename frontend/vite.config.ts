import { readFileSync } from "node:fs";
import { defineConfig } from "vite";

export default defineConfig(({ mode }) => {
  const synthetic = mode === "synthetic";
  const proxy = {
    "^/v1/investigate$": `http://127.0.0.1:${synthetic ? 8123 : 8000}`,
  };
  const local = { host: "127.0.0.1", strictPort: true, cors: false, proxy };
  return {
    envDir: false,
    envPrefix: [],
    build: { license: { fileName: "licenses.md" } },
    // Vite's JS license report does not include fonts referenced from CSS.
    plugins: [{
      name: "font-license",
      generateBundle() {
        const file = new URL(import.meta.resolve("@fontsource-variable/plus-jakarta-sans/LICENSE"));
        this.emitFile({ type: "asset", fileName: "font-license.txt", source: readFileSync(file) });
      },
    }],
    server: { ...local, port: synthetic ? 5174 : 5173 },
    preview: { ...local, port: 4173 },
  };
});
