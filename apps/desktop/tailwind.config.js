/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // 聆心基础色板占位，后续由设计稿替换
        night: {
          950: "#080b14",
          900: "#0d1220",
          800: "#151c2e",
          700: "#1f2940",
        },
        glow: {
          400: "#8ea8ff",
          300: "#b6c6ff",
        },
      },
      boxShadow: {
        soft: "0 18px 48px -24px rgba(142, 168, 255, 0.55)",
      },
    },
  },
  plugins: [],
};
