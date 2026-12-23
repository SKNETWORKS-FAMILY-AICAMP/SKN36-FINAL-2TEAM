import pytest

from data.common.storage import (
    StorageError,
    create_run_workspace,
    safe_path,
    require_file,
    describe_file,
    verify_file,
)


def test_create_workspace(tmp_path):
    workspace = create_run_workspace(
        "bok_base_rate",
        "test_run_001",
        tmp_path,
    )

    assert workspace.is_dir()
    assert (workspace / "raw").is_dir()
    assert (workspace / "interim").is_dir()
    assert (workspace / "processed/.staging").is_dir()
    assert (workspace / "rejected").is_dir()


def test_duplicate_workspace(tmp_path):
    create_run_workspace("bok_base_rate", "run_001", tmp_path)

    with pytest.raises(FileExistsError):
        create_run_workspace("bok_base_rate", "run_001", tmp_path)


@pytest.mark.parametrize(
    "relative",
    ["../secret", "/etc/passwd", "C:/secret", "raw/../../secret"],
)
def test_unsafe_path(tmp_path, relative):
    with pytest.raises(StorageError):
        safe_path(tmp_path, relative)


def test_invalid_identifier(tmp_path):
    with pytest.raises(StorageError):
        create_run_workspace("../invalid", "run_001", tmp_path)


def test_missing_file(tmp_path):
    with pytest.raises(FileNotFoundError):
        require_file(tmp_path, "missing.csv")


def test_empty_file(tmp_path):
    (tmp_path / "empty.csv").touch()

    with pytest.raises(StorageError):
        require_file(tmp_path, "empty.csv")


def test_file_integrity(tmp_path):
    path = tmp_path / "sample.csv"
    path.write_text("date,rate\n2026-12-18,0.0325")

    metadata = describe_file(tmp_path, "sample.csv")

    assert metadata["bytes"] > 0
    assert len(metadata["sha256"]) == 64

    assert verify_file(
        tmp_path,
        "sample.csv",
        metadata["sha256"],
    )

    path.write_text("modified")

    assert not verify_file(
        tmp_path,
        "sample.csv",
        metadata["sha256"],
    )