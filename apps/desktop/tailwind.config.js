/** @type {import('tailwindcss').Config} */
export default {
  content: ["./index.html", "./src/**/*.{ts,tsx}"],
  theme: {
    extend: {
      colors: {
        // 夜色书房：深靛夜幕 + 暖琥珀灯光（2026-12-20 界面改版）
        night: {
          950: "#070c16",
          900: "#0d1726",
          800: "#172234",
          700: "#27364c",
        },
        glow: {
          400: "#e9b472",
          300: "#f4d6a6",
        },
      },
      boxShadow: {
        soft: "0 24px 70px -30px rgba(0, 0, 0, 0.72)",
      },
    },
  },
  plugins: [],
};
