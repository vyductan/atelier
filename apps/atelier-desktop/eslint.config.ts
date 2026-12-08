import { defineConfig } from "eslint/config";

import { baseConfig } from "@acme/eslint-config/base";
import { reactConfig } from "@acme/eslint-config/react";

export default defineConfig([
  {
    ignores: ["dist/**", "src-tauri/**", "test-backend.js", "readme.docs-test.ts"],
  },
  ...baseConfig,
  ...reactConfig,
  {
    rules: {
      "no-restricted-imports": [
        "error",
        {
          patterns: [
            {
              group: ["@acme/ui/shadcn/*"],
              message: "Import from @acme/ui/components/* instead of @acme/ui/shadcn/*.",
            },
          ],
        },
      ],
    },
  },
]);
