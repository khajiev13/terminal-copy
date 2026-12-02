"""Serve the client release and public classroom snippets."""

import hashlib
import os
import re
from collections.abc import Mapping
from pathlib import Path
from typing import Any

from flask import Flask, Response, abort, jsonify, request, send_from_directory
from pymongo import MongoClient
from werkzeug.exceptions import HTTPException, TooManyRequests
from werkzeug.wrappers import Response as HTTPResponse

from .repository import (
    RepositoryError, SnippetRepository, StorageFull, StorageUnavailable, UsernameTaken,
    WriteLimitReached,
)


SITE_DIR = Path(__file__).resolve().parent.parent / "site"
MAX_BODY = 256 * 1024
IDENTIFIER = re.compile(r"[a-z0-9][a-z0-9_-]{0,63}")
BEARER = re.compile(r"(?i:Bearer) ([A-Za-z0-9_-]{43})")
PULL_CLIENT = "Terminal-Copy/1 (classroom CLI)"


def validate_address(user: str, snippet: str) -> None:
    if not IDENTIFIER.fullmatch(user) or not IDENTIFIER.fullmatch(snippet):
        abort(400, description="Invalid username or snippet ID.")


def publisher_verifier() -> str:
    auth = BEARER.fullmatch(request.headers.get("Authorization", ""))
    if not auth:
        abort(401, description="A publisher key is required.")
    return hashlib.sha256(auth[1].encode("ascii")).hexdigest()


def create_app(config: Mapping[str, Any] | None = None) -> Flask:
    app = Flask(__name__, static_folder=None)
    app.config.from_mapping(
        MONGO_URI=os.environ.get("MONGO_URI", "mongodb://mongodb:27017/?replicaSet=rs0"),
        MONGO_DATABASE="terminal_copy",
        MAX_STORAGE_BYTES=int(os.environ.get("MAX_STORAGE_BYTES", 64 * 1024 * 1024)),
        MAX_WRITES_PER_MINUTE=int(os.environ.get("MAX_WRITES_PER_MINUTE", 120)),
        MAX_CONTENT_LENGTH=MAX_BODY + 1,
    )
    app.config.update(config or {})
    mongo: MongoClient[dict[str, Any]] = MongoClient(
        app.config["MONGO_URI"], replicaSet="rs0", connect=False,
        serverSelectionTimeoutMS=2000, timeoutMS=8000,
    )
    app.extensions["mongo"] = mongo
    repository = SnippetRepository(
        mongo[app.config["MONGO_DATABASE"]],
        storage_budget=app.config["MAX_STORAGE_BYTES"],
        write_limit=app.config["MAX_WRITES_PER_MINUTE"],
    )
    register_routes(app, repository)
    return app


def register_routes(app: Flask, repository: SnippetRepository) -> None:
    @app.errorhandler(HTTPException)
    def http_error(exc: HTTPException) -> HTTPResponse:
        response = exc.get_response()
        response.set_data(app.json.dumps({"error": exc.description}))
        response.content_type = "application/json"
        return response

    @app.errorhandler(RepositoryError)
    def repository_error(exc: RepositoryError) -> HTTPResponse | tuple[Response, int]:
        if isinstance(exc, WriteLimitReached):
            return http_error(TooManyRequests(str(exc), retry_after=exc.retry_after))
        status = {UsernameTaken: 409, StorageFull: 507, StorageUnavailable: 503}
        return jsonify(error=str(exc)), status[type(exc)]

    @app.after_request
    def snippet_headers(response: Response) -> Response:
        if request.path.startswith("/v1/texts/"):
            response.headers["Cache-Control"] = "no-store"
            response.headers["X-Content-Type-Options"] = "nosniff"
        return response

    @app.get("/")
    def index() -> Response:
        return send_from_directory(SITE_DIR, "index.html")

    @app.get("/releases/<filename>")
    def release(filename: str) -> Response:
        return send_from_directory(SITE_DIR / "releases", filename)

    @app.get("/healthz")
    def health() -> Response:
        repository.check_ready()
        return jsonify(status="ok")

    @app.route("/v1/texts/<user>/<snippet>", methods=["GET", "PUT"])
    def snippet_text(user: str, snippet: str) -> Response:
        if request.method == "PUT":
            repository.count_write_attempt()
        validate_address(user, snippet)
        if request.method != "PUT":
            count_pull = request.method == "GET" and request.headers.get("User-Agent") == PULL_CLIENT
            text = repository.get_text(user, snippet, count_pull=count_pull)
            if text is None:
                abort(404, description="Snippet not found.")
            return Response(text, content_type="text/plain; charset=utf-8")

        verifier = publisher_verifier()
        body = request.get_data(cache=False)
        # Read one byte past the limit so a chunked body cannot be silently truncated.
        if len(body) > MAX_BODY:
            abort(413, description="Snippet exceeds 256 KiB.")
        if request.content_length is not None and len(body) != request.content_length:
            abort(400, description="The upload was incomplete. Try publishing again.")
        try:
            text = body.decode("utf-8")
        except UnicodeDecodeError:
            abort(400, description="Snippet must be UTF-8 text.")
        if "\0" in text:
            abort(400, description="Snippet must not contain a NUL character.")
        created = repository.save_text(user, snippet, verifier, text)
        return Response(status=201 if created else 200)

    @app.get("/v1/texts/<user>/<snippet>/stats")
    def snippet_stats(user: str, snippet: str) -> Response:
        validate_address(user, snippet)
        pulls = repository.get_pull_count(user, snippet, publisher_verifier())
        if pulls is None:
            abort(404, description="No statistics found for this publisher and snippet.")
        return jsonify(pulls=pulls)
