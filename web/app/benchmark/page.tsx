import type { Metadata, Viewport } from "next";

import { BenchmarkPage } from "../../components/benchmark-page";

export const metadata: Metadata = {
  title: "Benchmark · Tablecell",
  robots: { index: false },
};

export const viewport: Viewport = { themeColor: "#12302a" };

export default function Page() {
  return <BenchmarkPage />;
}
