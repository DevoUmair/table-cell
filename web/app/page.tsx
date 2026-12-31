import type { Metadata, Viewport } from "next";

import { CallPage } from "../components/call-page";

export const metadata: Metadata = {
  title: "Book a table by talking",
  description: "Call the restaurant from your browser to book, change or cancel a table.",
};

export const viewport: Viewport = { themeColor: "#0f2822", viewportFit: "cover" };

export default function Page() {
  return <CallPage />;
}
