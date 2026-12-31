// npm run phone: opens the page of `npm run dev` to a phone on the same Wi-Fi.
//
// Phones allow the microphone only on https, and `next dev` speaks plain http. This passes
// everything on and adds https. It is for trying things out. A server uses Caddy instead.

import { X509Certificate } from "node:crypto";
import { mkdirSync, readFileSync, writeFileSync } from "node:fs";
import http from "node:http";
import https from "node:https";
import net from "node:net";
import { generate } from "selfsigned";

import { addresses } from "./lib/addresses.mjs";

const PAGE = { host: "127.0.0.1", port: 3000 };
const PORT = 3443;
// Not in git. It is kept, so that the phone has to accept it only once.
const FOLDER = new URL("./node_modules/.cache/tablecell/", import.meta.url);
const FILE = new URL("phone-certificate.json", FOLDER);

async function certificate(ips) {
  try {
    const saved = JSON.parse(readFileSync(FILE, "utf8"));
    const known = new X509Certificate(saved.cert);
    if (new Date(known.validTo) > new Date() && ips.every((ip) => known.checkIP(ip))) return saved;
  } catch {
    // There is none yet, or it cannot be read.
  }
  const made = await generate([{ name: "commonName", value: "Tablecell on this computer" }], {
    algorithm: "sha256",
    extensions: [
      { name: "extKeyUsage", serverAuth: true },
      { name: "subjectAltName", altNames: ips.map((ip) => ({ type: 7, ip })) },
    ],
  });
  const pair = { key: made.private, cert: made.cert };
  mkdirSync(FOLDER, { recursive: true });
  writeFileSync(FILE, JSON.stringify(pair));
  return pair;
}

function pass(request, response) {
  const { url, method, headers } = request;
  const onward = http.request({ ...PAGE, path: url, method, headers }, (answer) => {
    response.writeHead(answer.statusCode, answer.headers);
    answer.pipe(response);
  });
  onward.on("error", () => {
    if (response.headersSent) return response.destroy();
    response.writeHead(502, { "Content-Type": "text/plain" });
    response.end("The page is not running. Start it on the computer with: npm run dev");
  });
  response.on("close", () => onward.destroy());
  request.pipe(onward);
}

/** The live connection that reloads the page after a change. */
function passLive(request, socket, head) {
  const onward = net.connect(PAGE, () => {
    const lines = [`${request.method} ${request.url} HTTP/1.1`];
    for (let i = 0; i < request.rawHeaders.length; i += 2) {
      lines.push(`${request.rawHeaders[i]}: ${request.rawHeaders[i + 1]}`);
    }
    onward.write(`${lines.join("\r\n")}\r\n\r\n`);
    onward.write(head);
    onward.pipe(socket).pipe(onward);
  });
  for (const side of [socket, onward]) {
    side.on("error", () => {
      socket.destroy();
      onward.destroy();
    });
  }
}

const ips = addresses();
if (ips.length === 0) {
  console.error("This computer is not on a network. Connect it to the same Wi-Fi as the phone.");
  process.exit(1);
}
https
  .createServer(await certificate(ips), pass)
  .on("upgrade", passLive)
  .listen(PORT, () => {
    console.log("\nOn a phone on the same Wi-Fi, open:\n");
    for (const ip of ips) console.log(`  https://${ip}:${PORT}`);
    console.log("\nThe phone warns about the certificate, because this computer made it.");
    console.log("Choose Advanced, then Proceed. On an iPhone: Show Details, then visit this website.\n");
  });
