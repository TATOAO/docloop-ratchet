"""Workspace for uploaded documents: one directory per document, a tree of versions, an action log."""

import json
import shutil
import tempfile
import threading
import zipfile
from datetime import datetime, timezone
from io import BytesIO
from pathlib import Path

from ratchet.protocol import digest

MAX_UPLOAD = 32 * 2**20  # Press's package limit
CALLERS = ("operator", "agent")


class UploadError(ValueError):
    pass


def now():
    return datetime.now(timezone.utc).isoformat(timespec="seconds").replace("+00:00", "Z")


def write_json(path, value):
    path.write_text(json.dumps(value, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")


def read_json(path):
    return json.loads(path.read_text(encoding="utf-8"))


def check_docx(data):
    if len(data) > MAX_UPLOAD:
        raise UploadError(f"File is larger than {MAX_UPLOAD // 2**20} MiB")
    if not zipfile.is_zipfile(BytesIO(data)):
        raise UploadError("Not a DOCX file: it is not a ZIP package")
    try:
        with zipfile.ZipFile(BytesIO(data)) as package:
            names = set(package.namelist())
    except zipfile.BadZipFile as exc:
        raise UploadError(f"Not a DOCX file: {exc}") from None
    if "word/document.xml" not in names:
        raise UploadError("Not a DOCX file: word/document.xml is missing")


def visible(doc, caller):
    if caller not in CALLERS:
        raise ValueError(f"unknown caller {caller!r}")
    return caller == "operator" or doc.get("visibility") == "agent"


class Store:
    def __init__(self, root):
        self.root = Path(root)
        self.docs = self.root / "docs"
        self.docs.mkdir(parents=True, exist_ok=True)
        self._lock = threading.Lock()

    def upload(self, data, title, caller="operator"):
        check_docx(data)
        doc_id = digest(data)
        target = self.docs / doc_id
        with self._lock:
            if target.exists():
                return self._doc(doc_id)
            staging = Path(tempfile.mkdtemp(prefix=".upload-", dir=self.root))
            try:
                doc = {"id": doc_id, "title": Path(title or "document.docx").name, "created": now(),
                       "visibility": "operator", "root": "v1", "uploaded_by": caller}
                vdir = staging / "versions" / "v1"
                vdir.mkdir(parents=True)
                (vdir / "doc.docx").write_bytes(data)
                write_json(vdir / "version.json", {"id": "v1", "parent": None, "ops": [], "sha256": doc_id,
                                                  "created": doc["created"]})
                write_json(staging / "doc.json", doc)
                staging.rename(target)
            finally:
                shutil.rmtree(staging, ignore_errors=True)
        self.log(doc_id, {"event": "upload", "caller": caller, "title": doc["title"]})
        return doc

    def _doc(self, doc_id):
        if len(doc_id) != 64 or not all(c in "0123456789abcdef" for c in doc_id):
            raise KeyError(doc_id)
        path = self.docs / doc_id / "doc.json"
        if not path.is_file():
            raise KeyError(doc_id)
        return read_json(path)

    def documents(self, caller):
        docs = [read_json(p) for p in self.docs.glob("*/doc.json")]
        return sorted((d for d in docs if visible(d, caller)), key=lambda d: d["created"], reverse=True)

    def document(self, doc_id, caller):
        doc = self._doc(doc_id)
        if not visible(doc, caller):
            raise KeyError(doc_id)
        versions = [read_json(p) for p in (self.docs / doc_id / "versions").glob("*/version.json")]
        versions.sort(key=lambda v: int(v["id"][1:]))
        return {**doc, "versions": versions}

    def doc_path(self, doc_id):
        self._doc(doc_id)
        return self.docs / doc_id

    def version_path(self, doc_id, vid):
        if not (isinstance(vid, str) and vid[:1] == "v" and vid[1:].isdigit()):
            raise KeyError(vid)
        path = self.doc_path(doc_id) / "versions" / vid
        if not (path / "version.json").is_file():
            raise KeyError(vid)
        return path

    def log(self, doc_id, event):
        line = json.dumps({"time": now(), **event}, ensure_ascii=False)
        with self._lock, (self.doc_path(doc_id) / "log.jsonl").open("a", encoding="utf-8") as stream:
            stream.write(line + "\n")
