import { defineConfig } from "@playwright/test";
import { fileURLToPath } from "node:url";

const python = process.platform === "win32" ? ".venv\\Scripts\\python.exe" : ".venv/bin/python";
const env = { GITHUB_TOKEN: "", GH_TOKEN: "", PYTHON_DOTENV_DISABLED: "1" };

export default defineConfig({
  testDir: "tests/browser",
  // All browser cases share a single process's admission limits and cache.
  workers: 1,
  forbidOnly: true,
  use: {
    baseURL: "http://127.0.0.1:4173",
    serviceWorkers: "block",
    colorScheme: "light",
    viewport: { width: 1440, height: 900 },
  },
  webServer: [
    {
      cwd: fileURLToPath(new URL("..", import.meta.url)),
      command: `${python} -m frontend.tests.offline_api`,
      url: "http://127.0.0.1:8123/ready",
      reuseExistingServer: false,
      env,
    },
    {
      command: "npm run demo",
      url: "http://127.0.0.1:5174",
      reuseExistingServer: false,
      env,
    },
    {
      command: "npm run preview -- --mode synthetic",
      url: "http://127.0.0.1:4173",
      reuseExistingServer: false,
      env,
    },
  ],
});
