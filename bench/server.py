"""HTTP front door for the Bench core. Every request needs the access key, as ?key= or the cookie it sets."""

import hmac
import json
import os
import secrets
from functools import wraps
from pathlib import Path

from starlette.applications import Starlette
from starlette.requests import Request
from starlette.responses import FileResponse, JSONResponse, PlainTextResponse
from starlette.routing import Route

from ratchet.protocol import contained

from .store import MAX_UPLOAD, UploadError

COOKIE = "bench_key"
CALLER = "operator"  # HTTP is the operator's door; agents come through MCP later
STATIC = Path(__file__).with_name("static")


def load_key(workspace):
    path = Path(workspace) / ".key"
    if path.is_file():
        return path.read_text().strip()
    path.parent.mkdir(parents=True, exist_ok=True)
    key = secrets.token_hex(24)
    path.write_text(key + "\n")
    path.chmod(0o600)
    return key


def create_app(bench, key, static_dir=STATIC):
    static_dir = Path(static_dir)

    def guarded(handler):
        @wraps(handler)
        async def wrapper(request: Request):
            given = request.query_params.get("key")
            supplied = given or request.cookies.get(COOKIE) or ""
            if not hmac.compare_digest(supplied.encode(), key.encode()):
                return PlainTextResponse("Forbidden: open the link with its key", status_code=403)
            try:
                response = await handler(request)
            except KeyError:
                response = JSONResponse({"error": "not found"}, status_code=404)
            except (UploadError, ValueError) as exc:
                response = JSONResponse({"error": str(exc)}, status_code=400)
            if given:
                response.set_cookie(COOKIE, key, httponly=True, samesite="strict", path="/")
            response.headers["Cache-Control"] = "no-store"
            return response
        return wrapper

    @guarded
    async def index(request):
        return FileResponse(static_dir / "index.html")

    @guarded
    async def static(request):
        return FileResponse(contained(static_dir, request.path_params["path"]))

    @guarded
    async def documents(request):
        if request.method == "POST":
            if int(request.headers.get("content-length") or 0) > MAX_UPLOAD + 2**20:
                return JSONResponse({"error": f"File is larger than {MAX_UPLOAD // 2**20} MiB"}, status_code=413)
            async with request.form() as form:
                upload = form.get("file")
                if upload is None or not hasattr(upload, "read"):
                    raise ValueError("Choose a .docx file to upload")
                data = await upload.read()
                name = upload.filename or "document.docx"
            return JSONResponse(bench.store.upload(data, name, CALLER))
        return JSONResponse({"documents": bench.store.documents(CALLER), "renderers": bench.renderers()})

    @guarded
    async def document(request):
        return JSONResponse(bench.store.document(request.path_params["doc"], CALLER))

    @guarded
    async def jobs(request):
        p = request.path_params
        if request.method == "POST":
            body = await request.json()
            if not isinstance(body, dict) or not isinstance(body.get("steps"), list):
                raise ValueError("Send {\"steps\": [...]}")
            return JSONResponse({"job": bench.submit(p["doc"], p["vid"], body["steps"], CALLER,
                                                     force=body.get("force") is True)})
        return JSONResponse({"jobs": bench.jobs(p["doc"], CALLER)})

    @guarded
    async def job(request):
        return JSONResponse(bench.job(request.path_params["job"], CALLER))

    @guarded
    async def render(request):
        p = request.path_params
        return JSONResponse(bench.latest_render(p["doc"], p["vid"], p["renderer"], CALLER))

    @guarded
    async def compare(request):
        p, q = request.path_params, request.query_params
        return JSONResponse(bench.latest_compare(p["doc"], p["vid"], q.get("left", "word"),
                                                 q.get("right", "press"), CALLER))

    @guarded
    async def files(request):
        doc_dir = bench.store.doc_path(request.path_params["doc"])
        bench.store.document(request.path_params["doc"], CALLER)
        try:
            path = contained(doc_dir, request.path_params["path"])
        except ValueError:
            return JSONResponse({"error": "bad path"}, status_code=400)
        if not path.is_file():
            raise KeyError(path.name)
        return FileResponse(path)

    routes = [
        Route("/", index),
        Route("/static/{path:path}", static),
        Route("/api/documents", documents, methods=["GET", "POST"]),
        Route("/api/documents/{doc}", document),
        Route("/api/documents/{doc}/jobs", jobs),
        Route("/api/documents/{doc}/versions/{vid}/jobs", jobs, methods=["GET", "POST"]),
        Route("/api/documents/{doc}/versions/{vid}/renders/{renderer}", render),
        Route("/api/documents/{doc}/versions/{vid}/compare", compare),
        Route("/api/jobs/{job}", job),
        Route("/api/files/{doc}/{path:path}", files),
    ]
    app = Starlette(routes=routes)
    app.state.bench = bench
    return app


def factory():
    """uvicorn --factory entry point; configuration comes from BENCH_CONFIG (JSON) set by `bench serve`."""
    from .core import Bench
    from .remote import Remote
    from .store import Store

    config = json.loads(os.environ["BENCH_CONFIG"])
    workspace = Path(config["workspace"])
    store = Store(workspace)
    remote = Remote(config["ssh_target"], config["win_root"], workspace / ".ssh")
    bench = Bench(store, remote, {"press": config["press"], "loupe": config["loupe"]},
                  preview_fonts=config["preview_fonts"])
    return create_app(bench, load_key(workspace))


