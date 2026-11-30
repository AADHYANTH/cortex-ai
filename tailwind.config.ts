import type { Config } from "tailwindcss";

const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        canvas: "#070809",
        panel: "#0e1013",
        raised: "#15181d",
        line: "#232830",
        ink: "#e8eaed",
        muted: "#8d95a1",
        signal: "#5eead4",
        amber: "#f5c66b",
        danger: "#f2777a",
      },
      fontFamily: {
        sans: ["var(--font-sans)", "ui-sans-serif", "system-ui", "sans-serif"],
        mono: ["ui-monospace", "SFMono-Regular", "Menlo", "monospace"],
      },
      keyframes: {
        pulseline: {
          "0%, 100%": { opacity: "0.35" },
          "50%": { opacity: "1" },
        },
      },
      animation: { pulseline: "pulseline 2.4s ease-in-out infinite" },
    },
  },
  plugins: [],
};

export default config;
