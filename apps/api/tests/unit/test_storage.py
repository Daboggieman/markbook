"""documents/storage.py — direct unit tests (ADR 005 seam, spec §10).

The storage seam is deliberately narrow: `put` (returns a checksum) and
`presigned_get` (a time-limited download URL). boto3 is lazy (never an API
dependency — only the worker puts) and the only storage available in the
dev/test venv is the filesystem backend (MinIO's distribution was archived
in 2025). These tests drive both backends directly at the protocol level,
plus the deterministic key layout, so the seam's contract is proven without
any object store.
"""

import hashlib
import sys
from uuid import uuid4

import pytest

from app.documents import storage
from app.documents.storage import (
    LocalStorage,
    S3Storage,
    checksum_of,
    get_storage,
    storage_key_for,
)
from app.platform.config import Settings


@pytest.fixture
def fs_settings(monkeypatch, tmp_path) -> Settings:
    settings = Settings(storage_backend="fs", storage_dir=str(tmp_path / "storage"))
    monkeypatch.setattr(storage, "get_settings", lambda: settings)
    return settings


class TestChecksum:
    def test_is_sha256_hex_of_the_bytes(self) -> None:
        digest = checksum_of(b"markbook")
        assert digest == hashlib.sha256(b"markbook").hexdigest()
        assert len(digest) == 64

    def test_deterministic_and_distinct(self) -> None:
        assert checksum_of(b"a") == checksum_of(b"a")
        assert checksum_of(b"a") != checksum_of(b"b")


class TestLocalStorage:
    def test_put_writes_bytes_and_returns_their_checksum(
        self, fs_settings: Settings
    ) -> None:
        store = LocalStorage()
        key = "schools/s1/cards/a1/e1/v1.pdf"
        digest = store.put(key, b"pdf-bytes")
        assert digest == checksum_of(b"pdf-bytes")
        path = storage.Path(fs_settings.storage_dir) / key
        assert path.read_bytes() == b"pdf-bytes"

    def test_put_creates_parent_directories(self, fs_settings: Settings) -> None:
        LocalStorage().put("a/b/c.pdf", b"x")
        assert (storage.Path(fs_settings.storage_dir) / "a" / "b" / "c.pdf").exists()

    def test_presigned_get_returns_the_storage_path(
        self, fs_settings: Settings
    ) -> None:
        store = LocalStorage()
        key = "schools/s1/cards/a1/e1/v1.pdf"
        store.put(key, b"body")
        assert store.presigned_get(key, 300) == f"{fs_settings.storage_dir}/{key}"

    def test_distinct_versions_are_distinct_objects_never_overwritten(
        self, fs_settings: Settings
    ) -> None:
        """Spec §10: a superseded object is never overwritten."""
        store = LocalStorage()
        v1 = "schools/s1/cards/a1/e1/v1.pdf"
        v2 = "schools/s1/cards/a1/e1/v2.pdf"
        store.put(v1, b"version-one")
        store.put(v2, b"version-two")
        root = storage.Path(fs_settings.storage_dir)
        assert (root / v1).read_bytes() == b"version-one"
        assert (root / v2).read_bytes() == b"version-two"


class TestStorageKeyFor:
    def test_layout_is_deterministic(self) -> None:
        s, a, e = uuid4(), uuid4(), uuid4()
        assert storage_key_for(
            school_id=s, assessment_id=a, enrolment_id=e, kind="report-cards", doc_version=1
        ) == f"schools/{s}/report-cards/{a}/{e}/v1.pdf"

    def test_version_is_part_of_the_immutable_key(self) -> None:
        s, a, e = uuid4(), uuid4(), uuid4()
        v1 = storage_key_for(
            school_id=s, assessment_id=a, enrolment_id=e, kind="report-cards", doc_version=1
        )
        v2 = storage_key_for(
            school_id=s, assessment_id=a, enrolment_id=e, kind="report-cards", doc_version=2
        )
        assert v1 != v2

    def test_kind_is_part_of_the_key(self) -> None:
        s, a, e = uuid4(), uuid4(), uuid4()
        cards = storage_key_for(
            school_id=s, assessment_id=a, enrolment_id=e, kind="report-cards", doc_version=1
        )
        transcript = storage_key_for(
            school_id=s, assessment_id=a, enrolment_id=e, kind="transcripts", doc_version=1
        )
        assert cards != transcript


class TestGetStorage:
    def test_fs_backend_returns_local_storage(self, fs_settings: Settings) -> None:
        assert isinstance(get_storage(), LocalStorage)

    def test_s3_backend_returns_s3_storage(
        self, monkeypatch, tmp_path
    ) -> None:
        settings = Settings(storage_backend="s3")
        monkeypatch.setattr(storage, "get_settings", lambda: settings)
        # Construction must not import boto3 (ADR 005) — assert the type and
        # that no client exists yet.
        store = get_storage()
        assert isinstance(store, S3Storage)
        assert store._client is None


class TestS3Seam:
    def test_missing_boto3_raises_the_documented_runtime_error(
        self, monkeypatch
    ) -> None:
        # Force `import boto3` to fail regardless of the venv, proving the
        # ADR 005 seam error the worker-free API surfaces.
        monkeypatch.setitem(sys.modules, "boto3", None)
        store = S3Storage()
        with pytest.raises(RuntimeError, match="boto3 is not installed"):
            store.put("k", b"data")
