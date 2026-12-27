import { defineConfig } from "@playwright/test";

export default defineConfig({
	testDir: "./tests/browser",
	testMatch: "**/*.e2e.ts",
	use: { browserName: "chromium", channel: "chromium" },
});
