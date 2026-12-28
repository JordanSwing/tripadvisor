import type { Config } from "tailwindcss";
const config: Config = {
  content: ["./app/**/*.{ts,tsx}", "./components/**/*.{ts,tsx}", "./lib/**/*.{ts,tsx}"],
  theme: { extend: { colors: { brand: { 50: "#eef7f6", 500: "#0f766e", 600: "#0d5f59", 700: "#0b4b46" } } } },
  plugins: [],
};
export default config;
