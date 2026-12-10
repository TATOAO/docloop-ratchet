# intake

The intake service of [docloop-spec 08 §5](https://github.com/TATOAO/docloop-spec/blob/main/08-corpus-intake.md#5-the-intake-service), as a Cloudflare Worker. Anyone can report a `.docx` that a DocLoop implementation gets wrong. The service writes the file, together with a `docloop.submission/1` record, to the private Quarantine bucket. Screening and triage happen later, elsewhere.

What it does:

- serves a form (`GET /`), a withdrawal form (`GET /withdraw`) and the terms (`GET /terms`, version `2026-12`);
- accepts submissions as `POST /submit` (form, answers with a receipt page) or `POST /api/submissions` (multipart, answers with JSON), and withdrawal requests as `POST /withdraw` or `POST /api/withdrawals`;
- requires Turnstile human verification, and limits each client to 5 and everyone together to 60 requests a minute;
- checks the size (at most 20 MiB), the ZIP signature and every field; discards the file name; keeps client addresses only as salted hashes inside the rate limiter;
- writes these objects to the bucket:

  | Object | Content |
  |---|---|
  | `files/<sha256>.docx` | the file, once per SHA-256 |
  | `records/<id>.json` | the submission record |
  | `contacts/<id>.json` | the contact address, only if one was given |
  | `withdrawals/<id>/<random>.json` | a withdrawal request: the ID and the SHA-256 of the token. A curator compares it with the record |

- writes only with signed, conditional PUTs (`If-None-Match: *`), so it never overwrites anything. It never reads, lists or deletes. The Hugging Face token behind its S3 credentials could do more than that, so scope the token to the Quarantine bucket alone.

**Closed mode.** While `INTAKE_MODE` is `closed`, every page and request needs the access key, as `?key=…` or as the `X-Intake-Key` header. Keep the service closed until screening exists and the oracle host is hardened ([08 §6.1](https://github.com/TATOAO/docloop-spec/blob/main/08-corpus-intake.md#61-the-oracle-host)).

## Develop and test

The service runs on Node 22 or later. Install the dependencies, then run the tests:

```sh
npm ci
npm test
```

The tests run the Worker under `wrangler dev` against a mock of the S3 gateway. They use Cloudflare's public Turnstile test keys, so they need to reach `challenges.cloudflare.com`. The records the Worker wrote are saved in `test-output/records/`. Validate them against the spec:

```sh
uv run --project ../../docloop-spec python ../../docloop-spec/tools/validate.py 'intake.schema.json#/$defs/Submission' test-output/records/*.json
```

## Deploy

This is done by the maintainer.

1. Create a Turnstile widget for the Worker's hostname. Put its site key in `TURNSTILE_SITE_KEY` in `wrangler.jsonc`.
2. Create a fine-grained Hugging Face token with write access to the Quarantine bucket only, then generate S3 credentials from it.
3. Set the secrets, each from a prompt:

   ```sh
   npx wrangler secret put S3_ACCESS_KEY_ID
   npx wrangler secret put S3_SECRET_ACCESS_KEY
   npx wrangler secret put TURNSTILE_SECRET
   npx wrangler secret put ADDRESS_SALT
   npx wrangler secret put ACCESS_KEY
   ```

4. Run `npx wrangler deploy`.

The secrets are never committed. `.dev.vars` files are ignored.
