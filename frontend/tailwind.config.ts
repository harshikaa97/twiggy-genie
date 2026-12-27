import type { Config } from "tailwindcss";

export default {
  content: ["./src/**/*.{js,ts,jsx,tsx,mdx}"],
  theme: { extend: { colors: { genie: { 50: "#fff8f1", 100: "#ffedd9", 500: "#f47721", 600: "#e86313", 700: "#c94c0b" } }, boxShadow: { soft: "0 16px 48px -30px rgba(79,53,34,.28)" } } },
  plugins: [],
} satisfies Config;
