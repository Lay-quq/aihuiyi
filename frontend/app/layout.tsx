import type { Metadata } from "next";
import "./globals.css";

export const metadata: Metadata = {
  title: "AI议会亭",
  description: "多智能体议会决策工作台"
};

export default function RootLayout({ children }: { children: React.ReactNode }) {
  return (
    <html lang="zh-CN">
      <body>{children}</body>
    </html>
  );
}

