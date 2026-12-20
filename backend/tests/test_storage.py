"""Pluggable object storage: local backend round trip, purge, isolation and the unconfigured case."""
import pytest

import storage
from conftest import H

PNG = b"\x89PNG\r\n\x1a\n" + b"\x00" * 64


@pytest.fixture()
def local_storage(tmp_path, monkeypatch):
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    monkeypatch.setenv("STORAGE_DIR", str(tmp_path))
    return tmp_path


def test_backend_autodetect(monkeypatch):
    for k in ("STORAGE_BACKEND", "S3_BUCKET", "EMERGENT_LLM_KEY", "STORAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    assert storage.backend() is None
    monkeypatch.setenv("STORAGE_DIR", "/tmp/x")
    assert storage.backend() == "local"
    monkeypatch.setenv("EMERGENT_LLM_KEY", "k")
    assert storage.backend() == "emergent"
    monkeypatch.setenv("S3_BUCKET", "b")
    assert storage.backend() == "s3"
    monkeypatch.setenv("STORAGE_BACKEND", "local")
    assert storage.backend() == "local"
    monkeypatch.setenv("STORAGE_BACKEND", "ftp")
    with pytest.raises(RuntimeError):
        storage.backend()


def test_local_path_cannot_escape_root(local_storage):
    with pytest.raises(ValueError):
        storage.put("../outside.txt", b"x", "text/plain")
    assert not (local_storage.parent / "outside.txt").exists()


def test_upload_without_storage_is_503(company, monkeypatch):
    for k in ("STORAGE_BACKEND", "S3_BUCKET", "EMERGENT_LLM_KEY", "STORAGE_DIR"):
        monkeypatch.delenv(k, raising=False)
    r = company["c"].post("/api/files/upload", headers=H(company["emp1"]),
                          files={"file": ("a.png", PNG, "image/png")})
    assert r.status_code == 503


def test_local_upload_download_and_purge(company, local_storage):
    c = company["c"]
    r = c.post("/api/files/upload", headers=H(company["emp1"]), files={"file": ("a.png", PNG, "image/png")})
    assert r.status_code == 200, r.text
    fid = r.json()["id"]
    stored = [p for p in local_storage.rglob("*") if p.is_file()]
    assert len(stored) == 1 and stored[0].read_bytes() == PNG

    got = c.get(f"/api/files/{fid}", headers=H(company["emp1"]))
    assert got.status_code == 200 and got.content == PNG
    assert got.headers["content-type"].startswith("image/png")
    # another supervisor's report cannot read it
    assert c.get(f"/api/files/{fid}", headers=H(company["emp2"])).status_code == 404

    # a file whose object vanished is a 404, not a 500
    stored[0].unlink()
    assert c.get(f"/api/files/{fid}", headers=H(company["emp1"])).status_code == 404

    r = c.post("/api/files/upload", headers=H(company["emp1"]), files={"file": ("b.png", PNG, "image/png")})
    assert r.status_code == 200
    assert len([p for p in local_storage.rglob("*") if p.is_file()]) == 1
    r = c.request("DELETE", f"/api/users/{company['emp1_id']}/purge", headers=H(company["hr"]),
                  json={"confirmation_text": "DELETE PERMANENTLY"})
    assert r.status_code == 200, r.text
    assert [p for p in local_storage.rglob("*") if p.is_file()] == []


def test_s3_backend_round_trip(monkeypatch):
    moto = pytest.importorskip("moto")
    import boto3
    monkeypatch.setenv("STORAGE_BACKEND", "s3")
    monkeypatch.setenv("S3_BUCKET", "worklog-test")
    monkeypatch.setenv("S3_REGION", "us-east-1")
    monkeypatch.setenv("AWS_ACCESS_KEY_ID", "testing")
    monkeypatch.setenv("AWS_SECRET_ACCESS_KEY", "testing")
    monkeypatch.delenv("S3_ENDPOINT_URL", raising=False)
    monkeypatch.setattr(storage, "_s3", None)
    with moto.mock_aws():
        boto3.client("s3", region_name="us-east-1").create_bucket(Bucket="worklog-test")
        assert storage.init() == "s3"
        assert storage.put("a/b.png", PNG, "image/png") == {"path": "a/b.png", "size": len(PNG)}
        assert storage.get("a/b.png") == (PNG, "image/png")
        assert storage.delete("a/b.png") is True
        with pytest.raises(Exception):
            storage.get("a/b.png")
    monkeypatch.setattr(storage, "_s3", None)
