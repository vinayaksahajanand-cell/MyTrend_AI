// A tiny static file server for the sample page (no dependencies). usage: node examples/browser/serve.mjs [port]   (default 3000, which is in the API's default CORS list)
// Serves the whole `examples` folder, so the page can import ../mytrend_client.mjs. Local development only.
import { createServer } from "node:http";
import { readFile } from "node:fs/promises";
import path from "node:path";
import { fileURLToPath } from "node:url";

const root = path.resolve(path.dirname(fileURLToPath(import.meta.url)), "..");
const types = { ".html": "text/html; charset=utf-8", ".mjs": "text/javascript; charset=utf-8", ".js": "text/javascript; charset=utf-8", ".json": "application/json", ".css": "text/css" };
const port = Number(process.argv[2] || process.env.PORT || 3000);
createServer(async (req, res) => {
  try {
    const url = new URL(req.url, "http://x");
    const file = path.resolve(root, "." + decodeURIComponent(url.pathname));
    if (!file.startsWith(root + path.sep)) { res.writeHead(403).end("forbidden"); return; }
    const body = await readFile(file);
    res.writeHead(200, { "Content-Type": types[path.extname(file)] || "application/octet-stream", "Cache-Control": "no-store" }).end(body);
  } catch { res.writeHead(404).end("not found"); }
}).listen(port, "127.0.0.1", () => console.log(`sample page: http://localhost:${port}/browser/index.html?base=http://localhost:8787&token=<token>`));
