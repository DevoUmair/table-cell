import type { Metadata, Viewport } from "next";

import { StaffPage } from "../../components/staff-page";

export const metadata: Metadata = {
  title: "Bookings · Tablecall",
  robots: { index: false },
};

export const viewport: Viewport = { themeColor: "#12302a" };

export default function Page() {
  return <StaffPage />;
}
