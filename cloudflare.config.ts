import { defineConfig } from "cf/config";

export default defineConfig({
  worker: {
    name: "devicebroker",
    compatibilityDate: "2026-12-11",
  },
});
