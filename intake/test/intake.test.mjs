// End-to-end tests: the Worker runs under `wrangler dev`; a mock of the Hugging
// Face S3 gateway records every request. Turnstile uses Cloudflare's public
// test keys, so the tests need network access to challenges.cloudflare.com.
//
// Records the Worker wrote are saved to test-output/records/ so that they can
// be validated against docloop-spec's schema:
//   python tools/validate.py 'intake.schema.json#/$defs/Submission' <dir>/*.json

import { test, before, after } from "node:test";
import assert from "node:assert/strict";
import { spawn } from "node:child_process";
import { createServer } from "node:http";
import { createHash } from "node:crypto";
import { mkdirSync, rmSync, writeFileSync, mkdtempSync } from "node:fs";
import { tmpdir } from "node:os";
import { join, dirname } from "node:path";
import { fileURLToPath } from "node:url";

const ROOT = join(dirname(fileURLToPath(import.meta.url)), "..");
const OUT = join(ROOT, "test-output");
const ACCESS_KEY = "test-access-key";
const TURNSTILE_PASS_SITE = "1x00000000000000000000AA";
const TURNSTILE_PASS_SECRET = "1x0000000000000000000000000000000AA";
const TURNSTILE_SPENT_SECRET = "3x0000000000000000000000000000000AA"; // always answers timeout-or-duplicate
const DUMMY_TOKEN = "XXXX.DUMMY.TOKEN.XXXX";
const PORT = 8800 + Math.floor(Math.random() * 100);
const BASE = `http://127.0.0.1:${PORT}`;
const SPENT_PORT = PORT + 100;

// ------------------------------------------------------------ mock S3 gateway

const objects = new Map(); // key -> Buffer
const requests = []; // { method, key, ifNoneMatch, signed }
let failWrites = false;
let mock, mockPort;
const workers = [];

function startMock() {
  return new Promise((resolve) => {
    mock = createServer((req, res) => {
      const chunks = [];
      req.on("data", (c) => chunks.push(c));
      req.on("end", () => {
        const path = decodeURIComponent(new URL(req.url, "http://x").pathname);
        const [, bucket, ...rest] = path.split("/");
        const key = rest.join("/");
        requests.push({
          method: req.method,
          bucket,
          key,
          ifNoneMatch: req.headers["if-none-match"],
          signed: String(req.headers.authorization || "").startsWith("AWS4-HMAC-SHA256 "),
        });
        if (req.method !== "PUT") return res.writeHead(405).end();
        if (failWrites) return res.writeHead(500).end();
        if (req.headers["if-none-match"] === "*" && objects.has(key)) return res.writeHead(412).end();
        objects.set(key, Buffer.concat(chunks));
        res.writeHead(200, { ETag: '"x"' }).end();
      });
    });
    mock.listen(0, "127.0.0.1", () => {
      mockPort = mock.address().port;
      resolve();
    });
  });
}

async function startWorker(port, turnstileSecret) {
  const dir = mkdtempSync(join(tmpdir(), "intake-"));
  const envFile = join(dir, "test.env");
  writeFileSync(
    envFile,
    [
      `INTAKE_MODE=closed`,
      `ACCESS_KEY=${ACCESS_KEY}`,
      `S3_ENDPOINT=http://127.0.0.1:${mockPort}`,
      `S3_BUCKET=docloop-quarantine`,
      `S3_ACCESS_KEY_ID=HFAKTEST`,
      `S3_SECRET_ACCESS_KEY=test-secret`,
      `TURNSTILE_SITE_KEY=${TURNSTILE_PASS_SITE}`,
      `TURNSTILE_SECRET=${turnstileSecret}`,
      `ADDRESS_SALT=test-salt`,
    ].join("\n") + "\n",
  );
  const worker = spawn(
    "npx",
    ["wrangler", "dev", "--port", String(port), "--inspector-port", String(port + 1000), "--ip", "127.0.0.1", "--env-file", envFile, "--show-interactive-dev-session=false", "--log-level", "warn"],
    { cwd: ROOT, stdio: ["ignore", "pipe", "pipe"], detached: true },
  );
  workers.push(worker);
  let log = "";
  worker.stdout.on("data", (d) => (log += d));
  worker.stderr.on("data", (d) => (log += d));
  for (let i = 0; i < 120; i++) {
    try {
      const res = await fetch(`http://127.0.0.1:${port}/healthz`);
      if (res.ok) return;
    } catch {}
    await new Promise((r) => setTimeout(r, 500));
  }
  throw new Error(`wrangler dev did not start:\n${log}`);
}

before(async () => {
  rmSync(OUT, { recursive: true, force: true });
  mkdirSync(join(OUT, "records"), { recursive: true });
  await startMock();
  await startWorker(PORT, TURNSTILE_PASS_SECRET);
  await startWorker(SPENT_PORT, TURNSTILE_SPENT_SECRET);
});

after(() => {
  for (const [key, body] of objects) {
    if (key.startsWith("records/")) writeFileSync(join(OUT, "records", key.slice(8)), body);
  }
  for (const worker of workers) {
    try {
      process.kill(-worker.pid, "SIGTERM");
    } catch {}
  }
  mock?.close();
});

// ------------------------------------------------------------ helpers

let clientCounter = 0;
function newClient() {
  clientCounter += 1;
  return `198.51.100.${clientCounter}`;
}

function docx(text = "hello") {
  // Only the ZIP signature matters to the intake service; screening comes later.
  return Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.from(`fake docx ${text} ${Math.random()}`)]);
}

function sha256(data) {
  return createHash("sha256").update(data).digest("hex");
}

function form(fields = {}, file = docx()) {
  const f = new FormData();
  const values = { terms: "yes", consent: "private", "cf-turnstile-response": DUMMY_TOKEN, ...fields };
  for (const [k, v] of Object.entries(values)) {
    if (v === undefined) continue;
    for (const item of [].concat(v)) f.append(k, item);
  }
  if (file) f.append("file", new Blob([file]), "Quarterly report – confidential.docx");
  return f;
}

async function post(path, body, { key = ACCESS_KEY, client = newClient(), header = true, base = BASE } = {}) {
  const headers = { "CF-Connecting-IP": client };
  if (key && header) headers["X-Intake-Key"] = key;
  const url = key && !header ? `${base}${path}?key=${encodeURIComponent(key)}` : `${base}${path}`;
  const res = await fetch(url, { method: "POST", body, headers });
  const type = res.headers.get("content-type") || "";
  return { res, body: type.includes("json") ? await res.json() : await res.text() };
}

function record(id) {
  return JSON.parse(objects.get(`records/${id}.json`).toString("utf8"));
}

// ------------------------------------------------------------ tests

test("closed mode refuses pages and submissions without the access key", async () => {
  assert.equal((await fetch(`${BASE}/`)).status, 403);
  assert.equal((await fetch(`${BASE}/?key=wrong`)).status, 403);
  const page = await fetch(`${BASE}/?key=${ACCESS_KEY}`);
  assert.equal(page.status, 200);
  const html = await page.text();
  assert.match(html, /data-sitekey="1x00000000000000000000AA"/);
  assert.match(html, /action="\/submit\?key=test-access-key"/);
  assert.match(page.headers.get("content-security-policy"), /frame-ancestors 'none'/);
  const before = requests.length;
  const { res, body } = await post("/api/submissions", form(), { key: "" });
  assert.equal(res.status, 403);
  assert.equal(body.error.code, "closed");
  assert.equal(requests.length, before, "nothing written");
});

test("the terms page is public", async () => {
  const res = await fetch(`${BASE}/terms`);
  assert.equal(res.status, 200);
  assert.match(await res.text(), /Version 2026-12/);
});

test("a private submission stores the file and a record, and returns a receipt", async () => {
  const file = docx("private");
  const { res, body } = await post("/api/submissions", form({ description: "Numbering indented too far.", impl: "press-rs", commit: "4C46DB0", views: ["final", "markup"] }, file));
  assert.equal(res.status, 201, JSON.stringify(body));
  assert.match(body.id, /^sub-\d{8}-[0-9a-f]{8}$/);
  assert.match(body.deletion_token, /^[A-Za-z0-9_-]{43}$/);
  assert.equal(body.terms_version, "2026-12");
  assert.deepEqual(objects.get(`files/${sha256(file)}.docx`), file);
  const rec = record(body.id);
  assert.deepEqual(rec, {
    schema: "docloop.submission/1",
    id: body.id,
    received_at: rec.received_at,
    channel: "report",
    sha256: sha256(file),
    size: file.length,
    consent: { level: "private", terms_version: "2026-12" },
    deletion_token_sha256: sha256(body.deletion_token),
    report: {
      description: "Numbering indented too far.",
      impl: "press-rs",
      commit: "4c46db0",
      views: [{ revisions: "final" }, { revisions: "markup", markup_mode: "inline" }],
    },
  });
  assert.match(rec.received_at, /^\d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ$/);
  const raw = objects.get(`records/${body.id}.json`).toString("utf8");
  assert.doesNotMatch(raw, /Quarterly|confidential/, "the original file name is not kept");
  assert.doesNotMatch(raw, /198\.51\.100/, "the client address is not kept");
});

test("a publishable submission records the license", async () => {
  const { res, body } = await post("/api/submissions", form({ consent: "publish", license: "CC0-1.0", rights: "yes" }));
  assert.equal(res.status, 201, JSON.stringify(body));
  assert.deepEqual(record(body.id).consent, { level: "publish", license: "CC0-1.0", terms_version: "2026-12" });
});

test("a license sent with private consent is not recorded", async () => {
  const { res, body } = await post("/api/submissions", form({ consent: "private", license: "CC-BY-4.0", rights: "yes" }));
  assert.equal(res.status, 201);
  assert.deepEqual(record(body.id).consent, { level: "private", terms_version: "2026-12" });
});

test("the same file twice is stored once, with two records", async () => {
  const file = docx("twice");
  const a = await post("/api/submissions", form({}, file));
  const b = await post("/api/submissions", form({}, file));
  assert.equal(a.res.status, 201);
  assert.equal(b.res.status, 201);
  assert.notEqual(a.body.id, b.body.id);
  const puts = requests.filter((r) => r.key === `files/${sha256(file)}.docx`);
  assert.equal(puts.length, 2);
  assert.equal([...objects.keys()].filter((k) => k === `files/${sha256(file)}.docx`).length, 1);
  assert.equal(record(b.body.id).sha256, sha256(file));
});

test("a contact address is stored apart from the record", async () => {
  const { res, body } = await post("/api/submissions", form({ contact: "someone@example.org" }));
  assert.equal(res.status, 201);
  assert.doesNotMatch(objects.get(`records/${body.id}.json`).toString(), /example\.org/);
  assert.deepEqual(JSON.parse(objects.get(`contacts/${body.id}.json`)), { id: body.id, contact: "someone@example.org" });
});

for (const [name, fields, file, status, code] of [
  ["missing human verification", { "cf-turnstile-response": "" }, docx(), 403, "verification_failed"],
  ["terms not accepted", { terms: undefined }, docx(), 400, "terms"],
  ["unknown consent", { consent: "public" }, docx(), 400, "consent"],
  ["publish without license", { consent: "publish", rights: "yes" }, docx(), 400, "license"],
  ["publish without rights", { consent: "publish", license: "CC-BY-4.0" }, docx(), 400, "rights"],
  ["bad implementation ID", { impl: "Press RS" }, docx(), 400, "impl"],
  ["bad commit", { commit: "xyz" }, docx(), 400, "commit"],
  ["unknown view", { views: "balloons" }, docx(), 400, "views"],
  ["description too long", { description: "字".repeat(2001) }, docx(), 400, "description"],
  ["bad contact", { contact: "not an address" }, docx(), 400, "contact"],
  ["no file", {}, null, 400, "file"],
  ["empty file", {}, Buffer.alloc(0), 400, "file"],
  ["not a ZIP", {}, Buffer.from("{\\rtf1 not a docx}"), 400, "not_docx"],
  ["larger than 20 MiB", {}, Buffer.concat([Buffer.from([0x50, 0x4b, 0x03, 0x04]), Buffer.alloc(20 * 1024 * 1024)]), 413, "size"],
]) {
  test(`rejects: ${name}`, async () => {
    const before = requests.length;
    const { res, body } = await post("/api/submissions", form(fields, file));
    assert.equal(res.status, status, JSON.stringify(body));
    assert.equal(body.error.code, code);
    assert.equal(requests.length, before, "nothing written");
  });
}

test("a spent or expired verification token is refused with Turnstile's reason", async () => {
  const before = requests.length;
  const { res, body } = await post("/api/submissions", form(), { base: `http://127.0.0.1:${SPENT_PORT}` });
  assert.equal(res.status, 403, JSON.stringify(body));
  assert.equal(body.error.code, "verification_failed");
  assert.match(body.error.message, /timeout-or-duplicate/);
  assert.equal(requests.length, before, "nothing written");
});

test("a description of exactly 2,000 characters is accepted", async () => {
  const { res, body } = await post("/api/submissions", form({ description: "字".repeat(2000) }));
  assert.equal(res.status, 201, JSON.stringify(body));
});

test("the HTML form flow returns a receipt page", async () => {
  const { res, body } = await post("/submit", form(), { header: false });
  assert.equal(res.status, 201);
  assert.match(body, /sub-\d{8}-[0-9a-f]{8}/);
  assert.match(body, /Save both now/);
  assert.match(body, /href="\/withdraw\?key=test-access-key"/);
});

test("a withdrawal request is stored with the token hash only", async () => {
  const sub = await post("/api/submissions", form());
  const f = new FormData();
  f.append("id", sub.body.id);
  f.append("token", sub.body.deletion_token);
  f.append("cf-turnstile-response", DUMMY_TOKEN);
  const { res, body } = await post("/api/withdrawals", f);
  assert.equal(res.status, 202, JSON.stringify(body));
  const key = [...objects.keys()].find((k) => k.startsWith(`withdrawals/${sub.body.id}/`));
  assert.ok(key, "withdrawal written");
  const w = JSON.parse(objects.get(key));
  assert.equal(w.token_sha256, record(sub.body.id).deletion_token_sha256);
  assert.doesNotMatch(objects.get(key).toString(), new RegExp(sub.body.deletion_token));
});

test("a malformed withdrawal is refused", async () => {
  const f = new FormData();
  f.append("id", "sub-1");
  f.append("token", "short");
  f.append("cf-turnstile-response", DUMMY_TOKEN);
  const { res, body } = await post("/api/withdrawals", f);
  assert.equal(res.status, 400);
  assert.equal(body.error.code, "bad_receipt");
});

test("storage failures are reported as 503 without details", async () => {
  failWrites = true;
  try {
    const { res, body } = await post("/api/submissions", form());
    assert.equal(res.status, 503);
    assert.equal(body.error.code, "storage");
  } finally {
    failWrites = false;
  }
});

test("one client is rate limited", async () => {
  const client = newClient();
  const statuses = [];
  for (let i = 0; i < 8; i++) statuses.push((await post("/api/submissions", form(), { client })).res.status);
  assert.ok(statuses.includes(429), `statuses: ${statuses}`);
  assert.ok(statuses.slice(0, 5).every((s) => s === 201), `statuses: ${statuses}`);
});

test("the service only ever sends signed, conditional PUTs to the Quarantine bucket", () => {
  assert.ok(requests.length > 0);
  for (const r of requests) {
    assert.equal(r.method, "PUT");
    assert.equal(r.bucket, "docloop-quarantine");
    assert.equal(r.ifNoneMatch, "*");
    assert.equal(r.signed, true);
    assert.match(r.key, /^(files\/[0-9a-f]{64}\.docx|records\/sub-\d{8}-[0-9a-f]{8}\.json|contacts\/sub-\d{8}-[0-9a-f]{8}\.json|withdrawals\/sub-\d{8}-[0-9a-f]{8}\/[0-9a-f]{16}\.json)$/);
  }
});
