import path from "path";
import { defineConfig } from "vitest/config";

export default defineConfig({
  test: {
    include: ["apps/atelier-desktop/src/**/*.{test,spec}.{ts,tsx}"],
    exclude: ["**/node_modules/**", "**/.git/**", "**/.worktrees/**"],
  },
  resolve: {
    // Keep Vitest on atelier-desktop's single React 19.3.1 instance even when
    // stale hoisted folders from pre-isolated installs exist in root node_modules.
    dedupe: ["react", "react-dom"],
    alias: {
      "react-dom": path.resolve(
        __dirname,
        "./apps/atelier-desktop/node_modules/react-dom",
      ),
      react: path.resolve(
        __dirname,
        "./apps/atelier-desktop/node_modules/react",
      ),
      "@testing-library/react": path.resolve(
        __dirname,
        "./@acme/ui/node_modules/@testing-library/react",
      ),
      "@": path.resolve(__dirname, "./apps/atelier-desktop/src"),
      "~": path.resolve(__dirname, "./apps/atelier-desktop/src"),
      "@acme/ui/components": path.resolve(
        __dirname,
        "./@acme/ui/src/components",
      ),
      "@acme/ui/shadcn": path.resolve(__dirname, "./@acme/ui/src/shadcn"),
      "@acme/ui/lib": path.resolve(__dirname, "./@acme/ui/src/lib"),
      "@acme/ui/icons": path.resolve(__dirname, "./@acme/ui/src/icons"),
      "@acme/ui/src": path.resolve(__dirname, "./@acme/ui/src"),
      "@acme/ui": path.resolve(__dirname, "./@acme/ui/src"),
    },
  },
});
