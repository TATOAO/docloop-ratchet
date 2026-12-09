// HTML pages of the intake service. No JavaScript of our own; the only script
// is the Turnstile widget.

export const TERMS_VERSION = "2026-12";

const SPEC = "https://github.com/TATOAO/docloop-spec/blob/main/08-corpus-intake.md";

export function escape(value) {
  return String(value).replace(/[&<>"']/g, (c) => ({ "&": "&amp;", "<": "&lt;", ">": "&gt;", '"': "&quot;", "'": "&#39;" })[c]);
}

function withKey(path, key) {
  return key ? `${path}?key=${encodeURIComponent(key)}` : path;
}

function layout(title, body) {
  return `<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<meta name="robots" content="noindex">
<title>${escape(title)} · DocLoop</title>
<style>
  :root { color-scheme: light dark; --fg: #1d1d1f; --muted: #5f6368; --line: #d0d4d9; --accent: #0b57d0; --bg: #fff; --panel: #f6f7f9; }
  @media (prefers-color-scheme: dark) { :root { --fg: #e8eaed; --muted: #a8adb4; --line: #3c4043; --accent: #8ab4f8; --bg: #16171a; --panel: #1f2125; } }
  * { box-sizing: border-box; }
  body { margin: 0; background: var(--bg); color: var(--fg); font: 16px/1.55 system-ui, -apple-system, "Segoe UI", "PingFang SC", "Microsoft YaHei", sans-serif; }
  main { max-width: 42rem; margin: 0 auto; padding: 2.5rem 1.25rem 4rem; }
  h1 { font-size: 1.6rem; margin: 0 0 .5rem; }
  p.lead { color: var(--muted); margin: 0 0 2rem; }
  fieldset { border: 1px solid var(--line); border-radius: 10px; padding: 1rem 1.25rem 1.25rem; margin: 0 0 1.25rem; }
  legend { font-weight: 600; padding: 0 .4rem; }
  label { display: block; margin: .75rem 0 .25rem; font-weight: 500; }
  label.inline { display: flex; gap: .5rem; align-items: baseline; font-weight: 400; margin: .5rem 0; }
  input[type=text], input[type=email], textarea, select { width: 100%; padding: .55rem .65rem; border: 1px solid var(--line); border-radius: 8px; background: var(--bg); color: var(--fg); font: inherit; }
  textarea { min-height: 7rem; resize: vertical; }
  .hint { color: var(--muted); font-size: .9rem; margin: .25rem 0 0; }
  button { margin-top: 1rem; padding: .7rem 1.4rem; border: 0; border-radius: 8px; background: var(--accent); color: var(--bg); font: inherit; font-weight: 600; cursor: pointer; }
  .panel { background: var(--panel); border-radius: 10px; padding: 1rem 1.25rem; margin: 1rem 0; }
  code.secret { display: block; font-size: 1.05rem; word-break: break-all; padding: .5rem 0; }
  a { color: var(--accent); }
  footer { margin-top: 3rem; color: var(--muted); font-size: .9rem; }
</style>
</head>
<body><main>
${body}
<footer>DocLoop is an open-source project. <a href="${SPEC}">How submissions are handled</a> · <a href="/terms">Terms (${TERMS_VERSION})</a></footer>
</main></body>
</html>`;
}

function turnstile(env) {
  if (!env.TURNSTILE_SITE_KEY) return `<p class="hint">Human verification is not configured.</p>`;
  return `<script src="https://challenges.cloudflare.com/turnstile/v0/api.js" async defer></script>
<div class="cf-turnstile" data-sitekey="${escape(env.TURNSTILE_SITE_KEY)}"></div>`;
}

export function formPage(env, key) {
  return layout("Report a document", `
<h1>Report a document DocLoop gets wrong</h1>
<p class="lead">Send us a .docx that renders or edits differently from Microsoft Word. By default it stays private: we use it to find and fix the problem, and never publish it.</p>
<form method="post" action="${escape(withKey("/submit", key))}" enctype="multipart/form-data">
<fieldset>
  <legend>Document</legend>
  <label for="file">.docx file, at most 20 MiB</label>
  <input id="file" name="file" type="file" accept=".docx,application/vnd.openxmlformats-officedocument.wordprocessingml.document" required>
  <p class="hint">Files with macros, embedded objects, linked images or links to other files are rejected for safety.</p>
  <label for="description">What is wrong?</label>
  <textarea id="description" name="description" maxlength="2000" placeholder="For example: the numbering on page 2 is indented further than in Word."></textarea>
  <label class="inline"><input type="checkbox" name="views" value="final"> The problem shows with tracked changes accepted (final)</label>
  <label class="inline"><input type="checkbox" name="views" value="markup"> The problem shows with tracked changes displayed (markup)</label>
  <label class="inline"><input type="checkbox" name="views" value="original"> The problem shows with tracked changes rejected (original)</label>
  <label for="impl">Implementation and commit, if you know them</label>
  <input id="impl" name="impl" type="text" placeholder="press-rs" autocomplete="off">
  <input id="commit" name="commit" type="text" placeholder="commit, for example 4c46db0" autocomplete="off" style="margin-top:.5rem">
</fieldset>
<fieldset>
  <legend>What may we do with it?</legend>
  <label class="inline"><input type="radio" name="consent" value="private" checked> <span><b>Keep it private.</b> Only the people who triage reports open it. It is used in our tests but never published or shown to AI agents.</span></label>
  <label class="inline"><input type="radio" name="consent" value="publish"> <span><b>It may be published</b> in the public DocLoop dataset, after review and after removing author names and metadata.</span></label>
  <label for="license">If it may be published, under which license?</label>
  <select id="license" name="license">
    <option value="">Choose a license</option>
    <option value="CC-BY-4.0">CC BY 4.0 (credit required)</option>
    <option value="CC0-1.0">CC0 1.0 (no conditions)</option>
  </select>
  <label class="inline"><input type="checkbox" name="rights" value="yes"> <span>If it may be published: I have the right to publish this document under that license, and it contains no one else's personal data.</span></label>
</fieldset>
<fieldset>
  <legend>Contact (optional)</legend>
  <label for="contact">Email, in case we have a question</label>
  <input id="contact" name="contact" type="email" maxlength="200" autocomplete="email">
  <p class="hint">Stored apart from the document and deleted once the report is triaged.</p>
</fieldset>
<label class="inline"><input type="checkbox" name="terms" value="yes" required> <span>I accept the <a href="/terms">terms</a>, and I am allowed to share this document with the DocLoop maintainers.</span></label>
${turnstile(env)}
<button type="submit">Send</button>
</form>
<p class="hint" style="margin-top:2rem"><a href="${escape(withKey("/withdraw", key))}">Withdraw an earlier submission</a></p>`);
}

export function receiptPage(env, receipt, key) {
  return layout("Thank you", `
<h1>Thank you</h1>
<p class="lead">Your document is in a private quarantine. It is checked automatically and then triaged by a person.</p>
<div class="panel">
  <div>Submission ID</div><code class="secret">${escape(receipt.id)}</code>
  <div>Deletion token</div><code class="secret">${escape(receipt.token)}</code>
</div>
<p><b>Save both now.</b> They are shown only once. With them you can <a href="${escape(withKey("/withdraw", key))}">withdraw the document</a> at any time; we cannot recover the token for you.</p>`);
}

export function withdrawPage(env, key) {
  return layout("Withdraw a submission", `
<h1>Withdraw a submission</h1>
<p class="lead">Enter the submission ID and deletion token from your receipt. The document is then deleted from every place we keep it.</p>
<form method="post" action="${escape(withKey("/withdraw", key))}" enctype="multipart/form-data">
<fieldset>
  <label for="id">Submission ID</label>
  <input id="id" name="id" type="text" required pattern="sub-[0-9]{8}-[0-9a-f]{8}" placeholder="sub-20261209-7f3a9c21" autocomplete="off">
  <label for="token">Deletion token</label>
  <input id="token" name="token" type="text" required autocomplete="off">
</fieldset>
${turnstile(env)}
<button type="submit">Withdraw</button>
</form>`);
}

export function withdrawDonePage(env, id, key) {
  return layout("Withdrawal requested", `
<h1>Withdrawal requested</h1>
<p class="lead">We will delete submission <code>${escape(id)}</code> once we have checked the token. If it was already published, it is removed from the public dataset as well.</p>
<p><a href="${escape(withKey("/", key))}">Back</a></p>`);
}

export function errorPage(env, message, key) {
  return layout("Problem", `
<h1>That did not work</h1>
<p class="lead">${escape(message)}</p>
<p><a href="${escape(withKey("/", key))}">Back</a></p>`);
}

export function termsPage(env) {
  return layout("Terms", `
<h1>Terms for submitting documents</h1>
<p class="lead">Version ${TERMS_VERSION}. The full rules are in <a href="${SPEC}">DocLoop specification 08</a>.</p>
<h2>What you may send</h2>
<p>Send only documents you are allowed to share with the DocLoop maintainers. Do not send documents that contain other people's personal data unless you have a legal basis to share it.</p>
<h2>Private (default)</h2>
<p>We store the document in private storage. The people who triage reports may open it to diagnose the problem, and we use it in our official tests. It is never published, never given to AI agents, and results that involve it are only reported as totals.</p>
<h2>Publication (only if you choose it)</h2>
<p>You confirm that you have the right to publish the document and license it under CC BY 4.0 or CC0 1.0. A person reviews it first, and we remove author names, document properties and image metadata before publishing. We may still decide to keep it private.</p>
<h2>What we keep, and for how long</h2>
<ul>
  <li>We do not keep the file name you uploaded.</li>
  <li>Documents waiting for triage: at most 90 days. Rejected documents: deleted within 7 days of the decision; we keep only their SHA-256 hash, to recognise repeats.</li>
  <li>Your contact address, if you gave one: deleted when the report is triaged, or after 90 days.</li>
  <li>Your network address is used only, as a salted hash, to limit how often submissions can be sent, and is not stored with your submission.</li>
  <li>Accepted documents: as long as they are part of the test corpus, or until you withdraw them.</li>
</ul>
<h2>Withdrawing</h2>
<p>With the submission ID and deletion token from your receipt, you can withdraw at any time. We then delete the document from private storage, and from the public dataset if it was published. Copies other people downloaded while it was public cannot be recalled. A published document is included in permanent archive snapshots only 90 days after it was first published.</p>`);
}
