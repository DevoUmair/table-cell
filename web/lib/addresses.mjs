import { networkInterfaces } from "node:os";

/** The addresses of this computer on the Wi-Fi or cable, such as 192.168.1.20. */
export function addresses() {
  return Object.values(networkInterfaces())
    .flatMap((list) => list ?? [])
    .filter((one) => one.family === "IPv4" && !one.internal)
    .map((one) => one.address);
}
