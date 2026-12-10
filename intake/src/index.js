// DocLoop intake service: docloop-spec 08 §5.
//
// Accepts one .docx per submission and writes it, with a docloop.submission/1
// record, to the private Quarantine bucket. It only ever issues conditional
// PUTs (If-None-Match: *): it never reads, lists, overwrites or deletes.
//
// Only the default export may be exported: Workers treat every named export of
// this module as an entry point.

import { AwsClient } from "aws4fetch";
import * as pages from "./pages.js";

const TERMS_VERSION = pages.TERMS_VERSION;
const MAX_BYTES = 20 * 1024 * 1024;
const MAX_FORM_OVERHEAD = 64 * 1024;
const MAX_DESCRIPTION = 2000;
const MAX_CONTACT = 200;
const IMPL_ID = /^[a-z0-9][a-z0-9-]{0,62}$/;
const COMMIT = /^[0-9a-f]{7,64}$/;
const SUBMISSION_ID = /^sub-[0-9]{8}-[0-9a-f]{8}$/;
const TOKEN = /^[A-Za-z0-9_-]{43}$/;
const EMAIL = /^[^\s@<>"]{1,64}@[^\s@<>"]{1,180}$/;
const LICENSES = ["CC-BY-4.0", "CC0-1.0"];
const VIEWS = {
  final: { revisions: "final" },
  original: { revisions: "original" },
  markup: { revisions: "markup", markup_mode: "inline" },
};
const ZIP_MAGIC = [0x50, 0x4b, 0x03, 0x04];

class HttpError extends Error {
  constructor(status, code, message) {
    super(message);
    this.status = status;
    this.code = code;
  }
}

export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const api = url.pathname.startsWith("/api/");
    try {
      return await route(request, env, url);
    } catch (err) {
      if (!(err instanceof HttpError)) {
        // Never log request content; the error type is enough to diagnose.
        console.error("intake: internal error", err && err.name);
        err = new HttpError(500, "internal", "Something went wrong on our side. Please try again later.");
      }
      if (api) return json(err.status, { error: { code: err.code, message: err.message } });
      return html(err.status, pages.errorPage(env, err.message, accessKeyFrom(url, null)));
    }
  },
};

async function route(request, env, url) {
  const { pathname } = url;
  const method = request.method;
  if (pathname === "/terms" && method === "GET") return html(200, pages.termsPage(env));
  if (pathname === "/healthz" && method === "GET") return json(200, { ok: true, mode: mode(env), terms_version: TERMS_VERSION });

  const routes = {
    "GET /": () => html(200, pages.formPage(env, accessKeyFrom(url, null))),
    "GET /withdraw": () => html(200, pages.withdrawPage(env, accessKeyFrom(url, null))),
    "POST /submit": () => submit(request, env, url, false),
    "POST /api/submissions": () => submit(request, env, url, true),
    "POST /withdraw": () => withdraw(request, env, url, false),
    "POST /api/withdrawals": () => withdraw(request, env, url, true),
  };
  const handler = routes[`${method} ${pathname}`];
  if (!handler) {
    const known = Object.keys(routes).some((r) => r.endsWith(` ${pathname}`));
    throw known ? new HttpError(405, "method_not_allowed", "Method not allowed.") : new HttpError(404, "not_found", "Not found.");
  }
  if (method === "GET") await requireAccess(env, accessKeyFrom(url, request));
  return handler();
}

// ---------------------------------------------------------------- access

function mode(env) {
  return env.INTAKE_MODE === "open" ? "open" : "closed";
}

// In closed mode the key comes in the X-Intake-Key header (API) or the ?key= query
// (pages and their forms), so that bodies from strangers are never parsed.
function accessKeyFrom(url, request) {
  return (request && request.headers.get("X-Intake-Key")) || url.searchParams.get("key") || "";
}

async function requireAccess(env, key) {
  if (mode(env) === "open") return;
  if (!env.ACCESS_KEY) throw new HttpError(503, "closed", "Intake is not open yet.");
  if (!(await sameSecret(key, env.ACCESS_KEY))) throw new HttpError(403, "closed", "Intake is not open yet.");
}

async function sameSecret(a, b) {
  const [ha, hb] = await Promise.all([sha256(new TextEncoder().encode(a)), sha256(new TextEncoder().encode(b))]);
  return crypto.subtle.timingSafeEqual(ha, hb);
}

async function rateLimit(request, env) {
  const ip = request.headers.get("CF-Connecting-IP") || "unknown";
  // Addresses are used only as salted hashes, and only inside the rate limiter.
  const clientKey = hex(await sha256(new TextEncoder().encode(`${env.ADDRESS_SALT || "docloop-dev-salt"}|${ip}`))).slice(0, 32);
  const checks = [];
  if (env.RL_CLIENT) checks.push(env.RL_CLIENT.limit({ key: clientKey }));
  if (env.RL_GLOBAL) checks.push(env.RL_GLOBAL.limit({ key: "global" }));
  for (const result of await Promise.all(checks)) {
    if (!result.success) throw new HttpError(429, "rate_limited", "Too many submissions. Please wait a minute and try again.");
  }
}

async function verifyHuman(form, env) {
  const token = form.get("cf-turnstile-response");
  if (typeof token !== "string" || token.length === 0 || token.length > 4096) {
    throw new HttpError(403, "verification_failed", "Human verification is missing. Please complete it and try again.");
  }
  if (!env.TURNSTILE_SECRET) throw new HttpError(503, "not_configured", "Intake is not configured yet.");
  const body = new FormData();
  body.append("secret", env.TURNSTILE_SECRET);
  body.append("response", token);
  let outcome;
  try {
    const res = await fetch("https://challenges.cloudflare.com/turnstile/v0/siteverify", { method: "POST", body });
    outcome = await res.json();
  } catch {
    throw new HttpError(503, "verification_unavailable", "Human verification is unavailable. Please try again later.");
  }
  if (!outcome || outcome.success !== true) {
    // Siteverify error codes are fixed words such as "timeout-or-duplicate"; they
    // carry nothing about the client and tell the submitter what to do.
    const codes = (Array.isArray(outcome?.["error-codes"]) ? outcome["error-codes"] : [])
      .filter((c) => typeof c === "string" && /^[a-z0-9-]{1,40}$/.test(c))
      .slice(0, 5);
    console.log(JSON.stringify({ event: "turnstile_failed", codes }));
    if (codes.includes("timeout-or-duplicate")) {
      throw new HttpError(
        403,
        "verification_failed",
        "Human verification expired or was already used (timeout-or-duplicate). Go back, wait for the check to renew or reload the page, and send the form again.",
      );
    }
    const detail = codes.length ? ` (${codes.join(", ")})` : "";
    throw new HttpError(403, "verification_failed", `Human verification failed${detail}. Please try again.`);
  }
}

async function readForm(request) {
  const length = Number(request.headers.get("Content-Length") || "0");
  if (length > MAX_BYTES + MAX_FORM_OVERHEAD) throw new HttpError(413, "size", "The file is larger than 20 MiB.");
  const type = request.headers.get("Content-Type") || "";
  if (!type.startsWith("multipart/form-data")) throw new HttpError(415, "bad_request", "Send the form as multipart/form-data.");
  try {
    return await request.formData();
  } catch {
    throw new HttpError(400, "bad_request", "The form could not be read.");
  }
}

// ---------------------------------------------------------------- submit

async function submit(request, env, url, api) {
  await requireAccess(env, accessKeyFrom(url, request));
  await rateLimit(request, env);
  const form = await readForm(request);
  await verifyHuman(form, env);
  const input = await parseSubmission(form);
  const receipt = await store(env, input);
  if (api) return json(201, { id: receipt.id, deletion_token: receipt.token, terms_version: TERMS_VERSION });
  return html(201, pages.receiptPage(env, receipt, accessKeyFrom(url, request)));
}

async function parseSubmission(form) {
  if (form.get("terms") !== "yes") throw new HttpError(400, "terms", "Please accept the terms.");

  const level = form.get("consent") || "private";
  if (level !== "private" && level !== "publish") throw new HttpError(400, "consent", "Unknown consent level.");
  const consent = { level, terms_version: TERMS_VERSION };
  if (level === "publish") {
    const license = form.get("license");
    if (!LICENSES.includes(license)) throw new HttpError(400, "license", "Choose CC-BY-4.0 or CC0-1.0 to allow publication.");
    if (form.get("rights") !== "yes") throw new HttpError(400, "rights", "Confirm that you have the right to publish this document.");
    consent.license = license;
  }

  const report = {};
  const description = text(form.get("description"));
  if (description) {
    if ([...description].length > MAX_DESCRIPTION) throw new HttpError(400, "description", "The description is longer than 2,000 characters.");
    report.description = description;
  }
  const impl = text(form.get("impl"));
  if (impl) {
    if (!IMPL_ID.test(impl)) throw new HttpError(400, "impl", "The implementation ID is not valid.");
    report.impl = impl;
  }
  const commit = text(form.get("commit")).toLowerCase();
  if (commit) {
    if (!COMMIT.test(commit)) throw new HttpError(400, "commit", "The commit must be 7 to 64 hexadecimal characters.");
    report.commit = commit;
  }
  const views = [...new Set(form.getAll("views"))];
  if (views.length) {
    if (!views.every((v) => v in VIEWS)) throw new HttpError(400, "views", "Unknown view.");
    report.views = views.map((v) => VIEWS[v]);
  }

  const contact = text(form.get("contact"));
  if (contact && (contact.length > MAX_CONTACT || !EMAIL.test(contact))) {
    throw new HttpError(400, "contact", "The contact address is not valid.");
  }

  const file = form.get("file");
  if (!file || typeof file === "string") throw new HttpError(400, "file", "Attach one .docx file.");
  if (file.size === 0) throw new HttpError(400, "file", "The file is empty.");
  if (file.size > MAX_BYTES) throw new HttpError(413, "size", "The file is larger than 20 MiB.");
  // The original file name is deliberately never read (08 §5).
  const bytes = new Uint8Array(await file.arrayBuffer());
  if (!ZIP_MAGIC.every((b, i) => bytes[i] === b)) throw new HttpError(400, "not_docx", "This is not a .docx file.");

  return { bytes, consent, report, contact };
}

function text(value) {
  if (typeof value !== "string") return "";
  return value.replace(/\u0000/g, "").trim();
}

async function store(env, input) {
  const s3 = storage(env);
  const sha = hex(await sha256(input.bytes));
  await s3.putIfAbsent(`files/${sha}.docx`, input.bytes, "application/vnd.openxmlformats-officedocument.wordprocessingml.document");

  const token = base64url(crypto.getRandomValues(new Uint8Array(32)));
  const receivedAt = isoSeconds(new Date());
  for (let attempt = 0; attempt < 3; attempt++) {
    const id = `sub-${receivedAt.slice(0, 10).replaceAll("-", "")}-${hex(crypto.getRandomValues(new Uint8Array(4)))}`;
    const record = {
      schema: "docloop.submission/1",
      id,
      received_at: receivedAt,
      channel: "report",
      sha256: sha,
      size: input.bytes.length,
      consent: input.consent,
      deletion_token_sha256: hex(await sha256(new TextEncoder().encode(token))),
    };
    if (Object.keys(input.report).length) record.report = input.report;
    const created = await s3.putIfAbsent(`records/${id}.json`, jsonBytes(record), "application/json");
    if (!created) continue; // ID collision: draw another.
    if (input.contact) {
      // Kept apart from the record, and deleted at triage (08 §9).
      await s3.putIfAbsent(`contacts/${id}.json`, jsonBytes({ id, contact: input.contact }), "application/json");
    }
    return { id, token };
  }
  throw new HttpError(503, "storage", "Storage is busy. Please try again.");
}

// ---------------------------------------------------------------- withdraw

async function withdraw(request, env, url, api) {
  await requireAccess(env, accessKeyFrom(url, request));
  await rateLimit(request, env);
  const form = await readForm(request);
  await verifyHuman(form, env);
  const id = text(form.get("id"));
  const token = text(form.get("token"));
  if (!SUBMISSION_ID.test(id) || !TOKEN.test(token)) {
    throw new HttpError(400, "bad_receipt", "Enter the submission ID and deletion token exactly as shown on your receipt.");
  }
  // The service cannot read records; a curator checks the token hash against the record.
  const request_ = {
    id,
    token_sha256: hex(await sha256(new TextEncoder().encode(token))),
    requested_at: isoSeconds(new Date()),
  };
  const key = `withdrawals/${id}/${hex(crypto.getRandomValues(new Uint8Array(8)))}.json`;
  await storage(env).putIfAbsent(key, jsonBytes(request_), "application/json");
  if (api) return json(202, { id, status: "requested" });
  return html(202, pages.withdrawDonePage(env, id, accessKeyFrom(url, request)));
}

// ---------------------------------------------------------------- storage

function storage(env) {
  if (!env.S3_ENDPOINT || !env.S3_BUCKET || !env.S3_ACCESS_KEY_ID || !env.S3_SECRET_ACCESS_KEY) {
    throw new HttpError(503, "not_configured", "Intake is not configured yet.");
  }
  const client = new AwsClient({
    accessKeyId: env.S3_ACCESS_KEY_ID,
    secretAccessKey: env.S3_SECRET_ACCESS_KEY,
    service: "s3",
    region: "us-east-1",
    retries: 2,
  });
  const base = `${env.S3_ENDPOINT.replace(/\/+$/, "")}/${env.S3_BUCKET}`;
  return {
    // Returns true if created, false if the key already existed. Never overwrites.
    async putIfAbsent(key, body, contentType) {
      let res;
      try {
        res = await client.fetch(`${base}/${key}`, {
          method: "PUT",
          headers: { "If-None-Match": "*", "Content-Type": contentType },
          body,
        });
      } catch {
        throw new HttpError(503, "storage", "Storage is unavailable. Please try again later.");
      }
      if (res.status === 412 || res.status === 409) return false;
      if (!res.ok) {
        console.error("intake: storage refused a write", res.status);
        throw new HttpError(503, "storage", "Storage is unavailable. Please try again later.");
      }
      return true;
    },
  };
}

// ---------------------------------------------------------------- helpers

async function sha256(bytes) {
  return new Uint8Array(await crypto.subtle.digest("SHA-256", bytes));
}

function hex(bytes) {
  return Array.from(bytes, (b) => b.toString(16).padStart(2, "0")).join("");
}

function base64url(bytes) {
  return btoa(String.fromCharCode(...bytes)).replaceAll("+", "-").replaceAll("/", "_").replace(/=+$/, "");
}

function isoSeconds(date) {
  return date.toISOString().replace(/\.\d{3}Z$/, "Z");
}

function jsonBytes(value) {
  return new TextEncoder().encode(JSON.stringify(value, null, 2) + "\n");
}

const SECURITY_HEADERS = {
  "Cache-Control": "no-store",
  "Referrer-Policy": "no-referrer",
  "X-Content-Type-Options": "nosniff",
};

function json(status, value) {
  return new Response(JSON.stringify(value), {
    status,
    headers: { ...SECURITY_HEADERS, "Content-Type": "application/json; charset=utf-8" },
  });
}

function html(status, body) {
  return new Response(body, {
    status,
    headers: {
      ...SECURITY_HEADERS,
      "Content-Type": "text/html; charset=utf-8",
      "Content-Security-Policy":
        "default-src 'none'; script-src https://challenges.cloudflare.com; frame-src https://challenges.cloudflare.com; " +
        "connect-src https://challenges.cloudflare.com; style-src 'unsafe-inline'; img-src 'self' data:; " +
        "form-action 'self'; base-uri 'none'; frame-ancestors 'none'",
      "X-Frame-Options": "DENY",
    },
  });
}
