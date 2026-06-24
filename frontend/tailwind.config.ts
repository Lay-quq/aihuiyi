import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        ink: "#18202A",
        panel: "#F7F8FA",
        line: "#D9DEE7",
        support: "#146C5A",
        oppose: "#9B3D35",
        chair: "#365B8C"
      }
    }
  },
  plugins: []
};

export default config;

