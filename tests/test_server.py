"""Set TEST_MONGO_URI to a local rs0 replica set for the storage integration tests."""

import hashlib
import io
import os
import secrets
from concurrent.futures import ThreadPoolExecutor
from threading import Barrier
from uuid import uuid4

import pytest
from bson import BSON
from pymongo import MongoClient

from server.app import create_app


KEY = secrets.token_urlsafe(32)
OTHER_KEY = secrets.token_urlsafe(32)
MAX_BODY = 256 * 1024


@pytest.fixture
def storage():
    uri = os.environ.get("TEST_MONGO_URI")
    if not uri:
        pytest.skip("set TEST_MONGO_URI to run against a local rs0 replica set")
    name = "terminal_copy_test_" + uuid4().hex
    mongo = MongoClient(uri, serverSelectionTimeoutMS=3000)
    workers = []

    def worker(**settings):
        app = create_app({"MONGO_URI": uri, "MONGO_DATABASE": name, **settings})
        workers.append(app)
        return app.test_client()

    try:
        yield worker, mongo[name]
    finally:
        for app in workers:
            app.extensions["mongo"].close()
        mongo.drop_database(name)
        mongo.close()


def put(client, user="teacher", snippet="demo", body=b"first", key=KEY):
    headers = {"Authorization": "Bearer " + key} if key else {}
    return client.put(f"/v1/texts/{user}/{snippet}", data=body, headers=headers)


def fetch(client, user="teacher", snippet="demo"):
    return client.get(f"/v1/texts/{user}/{snippet}")


def race(function, items):
    barrier = Barrier(len(items))

    def start(item):
        barrier.wait(timeout=10)
        return function(item)

    with ThreadPoolExecutor(len(items)) as pool:
        return list(pool.map(start, items))


def test_install_page_and_release_download_without_database(tmp_path, monkeypatch):
    (tmp_path / "index.html").write_text("<h1>Install</h1>", encoding="utf-8")
    (tmp_path / "releases").mkdir()
    (tmp_path / "releases" / "example.whl").write_bytes(b"wheel")
    monkeypatch.setattr("server.app.SITE_DIR", tmp_path)
    app = create_app({"MONGO_URI": "mongodb://127.0.0.1:1/?replicaSet=rs0"})
    try:
        client = app.test_client()
        assert client.get("/").data == b"<h1>Install</h1>"
        assert client.get("/releases/example.whl").data == b"wheel"
        assert client.get("/releases/missing.whl").status_code == 404
        assert client.get("/server/app.py").status_code == 404
        unavailable = client.get("/healthz")
        assert unavailable.status_code == 503
        assert unavailable.json["error"]
    finally:
        app.extensions["mongo"].close()


def test_claim_retry_replace_and_read_exact_public_text(storage):
    worker, database = storage
    client = worker()
    assert client.get("/healthz").status_code == 200
    assert fetch(client).status_code == 404
    assert put(client).status_code == 201
    assert put(client).status_code == 200  # retry after a lost response
    exact = "\tλ\r\n🍏\r\n\n".encode()
    assert put(client, body=exact).status_code == 200
    response = fetch(client)
    assert response.data == exact
    assert response.content_type == "text/plain; charset=utf-8"
    assert response.cache_control.no_store
    assert response.headers["X-Content-Type-Options"] == "nosniff"
    doc = database.publishers.find_one({"_id": "teacher"})
    assert doc["owner_verifier"] == hashlib.sha256(KEY.encode()).hexdigest()
    assert doc["texts"] == {"demo": exact.decode()}
    assert KEY.encode() not in BSON.encode(doc)
    assert put(client, user="pupil", key=OTHER_KEY, body=b"").status_code == 201
    assert fetch(client, user="pupil").status_code == 200
    assert fetch(client, user="pupil").data == b""
    assert put(client, key=OTHER_KEY).status_code == 409
    assert fetch(client).data == exact


def test_rejected_requests_preserve_bytes_and_leave_unclaimed_names(storage):
    worker, db = storage
    client = worker()
    assert put(client, body=b"x" * MAX_BODY).status_code == 201
    for body, expected in [(b"\xff", 400), (b"a\x00b", 400), (b"x" * (MAX_BODY + 1), 413)]:
        for user in ("teacher", "new"):
            response = put(client, user=user, body=body)
            assert response.status_code == expected
            assert response.json["error"]
    for key in (None, "short", "!" * 43):
        assert put(client, user="new", key=key).status_code == 401
    assert fetch(client).data == b"x" * MAX_BODY
    assert db.publishers.count_documents({}) == 1

    # Gunicorn gives Werkzeug a terminated stream without Content-Length for
    # chunked uploads. An oversized stream must never become a truncated save.
    response = client.put(
        "/v1/texts/teacher/demo",
        headers={"Authorization": "Bearer " + KEY},
        environ_overrides={"CONTENT_LENGTH": "", "wsgi.input_terminated": True,
                           "wsgi.input": io.BytesIO(b"z" * (MAX_BODY + 20))},
    )
    assert response.status_code == 413
    assert fetch(client).data == b"x" * MAX_BODY


def test_only_valid_identifiers_allow_publishing(storage):
    worker, _ = storage
    client = worker()
    for invalid in ("-bad", "_bad", "UPPER", "é", "nested.key", "x" * 65):
        assert put(client, user=invalid).status_code == 400
        assert put(client, snippet=invalid).status_code == 400
        assert fetch(client, snippet=invalid).status_code == 400
    user = "7" + "a" * 63
    for snippet in ("0", "01", "a_b-c", "b" * 64):
        assert put(client, user=user, snippet=snippet, body=snippet.encode()).status_code == 201
        assert fetch(client, user=user, snippet=snippet).data == snippet.encode()


def test_interrupted_upload_preserves_the_previous_snippet(storage):
    worker, _ = storage
    client = worker()
    assert put(client, body=b"previous version").status_code == 201
    response = client.put(
        "/v1/texts/teacher/demo",
        headers={"Authorization": "Bearer " + KEY},
        environ_overrides={"CONTENT_LENGTH": "16", "wsgi.input_terminated": True,
                           "wsgi.input": io.BytesIO(b"partial")},
    )
    assert response.status_code == 400
    assert response.json["error"]
    assert fetch(client).data == b"previous version"


def test_concurrent_claims_and_parallel_updates(storage):
    worker, db = storage
    clients = [worker(), worker()]
    keys = [KEY, OTHER_KEY]
    statuses = race(lambda i: put(clients[i], key=keys[i]).status_code, range(2))
    assert sorted(statuses) == [201, 409]
    winner = keys[statuses.index(201)]
    assert put(clients[0], key=winner).status_code == 200
    assert race(lambda i: put(clients[i], snippet=str(i), body=str(i).encode(),
                              key=winner).status_code, range(2)) == [201, 201]
    assert put(clients[0], snippet="0", body=b"updated", key=winner).status_code == 200
    assert fetch(clients[0], snippet="0").data == b"updated"
    assert fetch(clients[0], snippet="1").data == b"1"
    assert db.publishers.count_documents({}) == 1


def test_private_pull_counts_survive_republishing(storage):
    worker, db = storage
    client = worker()
    path = "/v1/texts/teacher/demo"
    cli = {"User-Agent": "Terminal-Copy/1 (classroom CLI)"}
    owner = {"Authorization": "Bearer " + KEY}
    # Simulate a snippet published before the server began recording downloads.
    db.publishers.insert_one({"_id": "teacher", "texts": {"demo": "", "other": "old"},
                              "owner_verifier": hashlib.sha256(KEY.encode()).hexdigest()})
    assert client.get(path + "/stats", headers=owner).json == {"pulls": 0}
    assert client.get(path + "/stats").status_code == 401
    assert client.get(path + "/stats", headers={"Authorization": "Bearer " + OTHER_KEY}).status_code == 404
    assert client.get(path, headers={"User-Agent": "browser"}).data == b""
    assert client.head(path, headers=cli).status_code == 200
    assert client.get("/v1/texts/teacher/missing", headers=cli).status_code == 404
    assert client.get("/v1/texts/teacher/missing/stats", headers=owner).status_code == 404
    assert client.get(path, headers=cli).data == b""
    assert put(client, body=b"new text").status_code == 200
    assert client.get(path, headers=cli).data == b"new text"
    for _ in range(2):
        stats = client.get(path + "/stats", headers={**owner, **cli})
        assert stats.cache_control.no_store
        assert stats.json == {"pulls": 2}
    assert client.get("/v1/texts/teacher/other/stats", headers=owner).json == {"pulls": 0}
    assert put(client, user="pupil", key=OTHER_KEY).status_code == 201
    pupil = {"Authorization": "Bearer " + OTHER_KEY}
    assert client.get("/v1/texts/pupil/demo/stats", headers=pupil).json == {"pulls": 0}
    assert client.get("/v1/texts/pupil/demo/stats", headers=owner).status_code == 404


def test_concurrent_first_pulls_are_all_counted(storage):
    worker, _ = storage
    clients = [worker() for _ in range(8)]
    assert put(clients[0]).status_code == 201
    path = "/v1/texts/teacher/demo"
    cli = {"User-Agent": "Terminal-Copy/1 (classroom CLI)"}
    assert race(lambda client: client.get(path, headers=cli).data, clients) == [b"first"] * len(clients)
    response = clients[0].get(path + "/stats", headers={"Authorization": "Bearer " + KEY})
    assert response.json == {"pulls": len(clients)}


def test_storage_budget_includes_bson_and_rolls_back_failed_changes(storage):
    worker, db = storage
    old = b"o" * 256
    teacher_cost = len(BSON.encode({"_id": "teacher", "owner_verifier": "0" * 64,
                                    "texts": {"demo": old.decode()}}))
    client = worker(MAX_STORAGE_BYTES=teacher_cost)
    assert put(client, body=old).status_code == 201
    assert put(client, body=old).status_code == 200
    assert put(client, body=old + b"a").status_code == 507
    assert put(client, user="pupil", body=b"").status_code == 507
    assert fetch(client).data == old
    assert fetch(client, user="pupil").status_code == 404
    assert put(client, body=b"").status_code == 200
    assert put(client, user="pupil", key=OTHER_KEY, body=b"ok").status_code == 201
    assert db.publishers.count_documents({}) == 2


def test_concurrent_claims_share_one_global_budget(storage):
    worker, _ = storage
    clients = [worker(MAX_STORAGE_BYTES=450), worker(MAX_STORAGE_BYTES=450)]
    statuses = race(lambda i: put(clients[i], user=f"pupil{i}", body=b"x" * 180).status_code,
                    range(2))
    assert sorted(statuses) == [201, 507]
    for i, status in enumerate(statuses):
        assert fetch(clients[0], user=f"pupil{i}").status_code == (200 if status == 201 else 404)


def test_database_rejection_rolls_back_a_storage_reservation(storage):
    worker, db = storage
    budget = len(BSON.encode({"_id": "teacher", "owner_verifier": "0" * 64,
                              "texts": {"demo": "fine"}}))
    client = worker(MAX_STORAGE_BYTES=budget)
    assert put(client, body=b"old").status_code == 201
    # Make a real publisher update fail in MongoDB after the budget increment.
    db.command("collMod", "publishers", validator={"texts.demo": {"$ne": "nope"}})
    response = put(client, body=b"nope")
    assert response.status_code == 503
    assert response.json["error"]
    assert fetch(client).data == b"old"
    assert put(client, body=b"fine").status_code == 200
    assert fetch(client).data == b"fine"


def test_mongo_document_ceiling_preserves_previous_contents(storage):
    worker, _ = storage
    client = worker(MAX_WRITES_PER_MINUTE=300)
    block = b"x" * MAX_BODY
    assert put(client, body=b"keep").status_code == 201
    for i in range(63):
        assert put(client, snippet=str(i), body=block).status_code == 201
    assert put(client, body=block).status_code == 507
    assert fetch(client).data == b"keep"
    assert fetch(client, snippet="62").data == block


def test_rate_limit_shared_across_workers_releases_each_minute(storage, monkeypatch):
    worker, _ = storage
    monkeypatch.setattr("server.repository.time", lambda: 1200)
    clients = [worker(MAX_WRITES_PER_MINUTE=2) for _ in range(3)]
    statuses = race(lambda i: put(clients[i], user=f"pupil{i}").status_code, range(3))
    assert sorted(statuses) == [201, 201, 429]
    denied = put(clients[0])
    assert denied.status_code == 429
    assert denied.headers["Retry-After"] == "60"
    assert fetch(clients[0], user=f"pupil{statuses.index(201)}").data == b"first"
    monkeypatch.setattr("server.repository.time", lambda: 1260)
    assert put(clients[0], key=None).status_code == 401
    assert put(clients[1]).status_code == 201
    assert put(clients[2]).status_code == 429
