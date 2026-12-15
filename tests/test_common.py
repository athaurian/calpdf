import errno
import fcntl
import os
import sys
import tempfile
import threading
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

import pytest

from calpdf.common import (
    AppError,
    ToolFailedError,
    ToolMissingError,
    atomic_replace,
    atomic_write,
    detect_swap,
    ensure_backup,
    format_page_range,
    lock_file_for,
    locked_path,
    locked_paths,
    message,
    normalize_paths,
    require_absent_output,
    require_tool,
    run_ordered,
    run_tool,
    same_path,
    validate_input_file,
    validate_output_dir,
    warn_about_stale_backup,
)


class TestMessage:
    def test_with_text(self):
        assert message(ValueError("boom")) == "boom"

    def test_empty_falls_back_to_class_name(self):
        assert message(ValueError()) == "ValueError"

    def test_whitespace_only_falls_back(self):
        assert message(ValueError("   ")) == "ValueError"


class TestRunOrdered:
    def test_preserves_input_order_when_futures_finish_out_of_order(self):
        def work(value: int) -> int:
            time.sleep((5 - value) * 0.01)
            return value * 2

        with ThreadPoolExecutor(max_workers=3) as pool:
            assert run_ordered(pool, work, [1, 2, 3, 4, 5]) == [2, 4, 6, 8, 10]


class TestSamePath:
    def test_different(self, tmp_path: Path):
        assert same_path(tmp_path / "a.pdf", tmp_path / "b.pdf") is False

    def test_resolves_relative(self, tmp_path: Path):
        a = tmp_path / "sub" / ".." / "a.pdf"
        b = tmp_path / "a.pdf"
        assert same_path(a, b) is True


class TestNormalizePaths:
    def test_normal_file(self):
        out, bak = normalize_paths(Path("book.pdf"))
        assert out == Path("book.pdf")
        assert bak == Path("book.pdf.bak")

    def test_bak_file(self):
        out, bak = normalize_paths(Path("book.pdf.bak"))
        assert out == Path("book.pdf")
        assert bak == Path("book.pdf.bak")


class TestEnsureBackup:
    def test_backup_already_exists(self, tmp_path: Path):
        bak = tmp_path / "f.pdf.bak"
        bak.write_text("original")
        result = ensure_backup(tmp_path / "f.pdf", bak)
        assert result == bak

    def test_creates_backup_from_output(self, tmp_path: Path):
        out = tmp_path / "f.pdf"
        bak = tmp_path / "f.pdf.bak"
        out.write_text("data")
        result = ensure_backup(out, bak)
        assert result == bak
        assert bak.read_text() == "data"

    def test_neither_exists(self, tmp_path: Path):
        with pytest.raises(AppError, match="Neither"):
            ensure_backup(tmp_path / "x.pdf", tmp_path / "x.pdf.bak")

    def test_stale_backup_warns_only_when_asked(self, tmp_path: Path, capsys):
        out = tmp_path / "f.pdf"
        bak = tmp_path / "f.pdf.bak"
        bak.write_text("old")
        out.write_text("new")
        os.utime(bak, (1_000_000, 1_000_000))
        os.utime(out, (2_000_000, 2_000_000))
        ensure_backup(out, bak)
        assert "older than" not in capsys.readouterr().err
        warn_about_stale_backup(out, bak)
        captured = capsys.readouterr()
        assert "older than" in captured.err
        assert "--from-backup" in captured.err

    def test_fresh_backup_does_not_warn(self, tmp_path: Path, capsys):
        out = tmp_path / "f.pdf"
        out.write_text("data")
        ensure_backup(out, out.with_name(out.name + ".bak"))
        captured = capsys.readouterr()
        assert "older than" not in captured.err

    def test_failed_copy_does_not_leave_a_backup(self, tmp_path: Path, monkeypatch):
        out = tmp_path / "f.pdf"
        out.write_bytes(b"data")
        bak = tmp_path / "f.pdf.bak"

        def fail(source, target):
            Path(target).write_bytes(b"partial")
            raise OSError("disk full")

        monkeypatch.setattr("calpdf.common.shutil.copy2", fail)

        with pytest.raises(AppError, match="Could not create backup"):
            ensure_backup(out, bak)

        assert not bak.exists()
        assert [entry.name for entry in tmp_path.iterdir()] == ["f.pdf"]


class TestValidateInputFile:
    def test_missing(self, tmp_path: Path):
        with pytest.raises(AppError, match="not found"):
            validate_input_file(tmp_path / "nope.pdf")

    def test_exists(self, tmp_path: Path):
        f = tmp_path / "yes.pdf"
        f.write_text("ok")
        validate_input_file(f)


class TestValidateOutputDir:
    def test_parent_missing(self, tmp_path: Path):
        with pytest.raises(AppError, match="does not exist"):
            validate_output_dir(tmp_path / "no_such_dir" / "out.pdf")

    def test_path_is_directory(self, tmp_path: Path):
        d = tmp_path / "somedir"
        d.mkdir()
        with pytest.raises(AppError, match="is a directory"):
            validate_output_dir(d)

    def test_valid(self, tmp_path: Path):
        validate_output_dir(tmp_path / "out.pdf")


class TestDetectSwap:
    def test_swapped(self):
        result = detect_swap(Path("cover.jpg"), Path("book.pdf"))
        assert result is not None
        assert "swapped" in result.lower()

    def test_correct_order(self):
        assert detect_swap(Path("book.pdf"), Path("cover.jpg")) is None

    def test_input_not_pdf_image_is_pdf(self):
        result = detect_swap(Path("notes.txt"), Path("cover.pdf"))
        assert result is not None
        assert "INPUT_PDF to be a PDF" in result

    def test_both_pdf(self):
        assert detect_swap(Path("a.pdf"), Path("b.pdf")) is None


class TestAtomicWrite:
    def test_replaces_target_and_preserves_mode(self, tmp_path: Path):
        target = tmp_path / "out.bin"
        target.write_bytes(b"old")
        target.chmod(0o644)
        seen: dict[str, object] = {}

        def writer(temp: Path) -> None:
            seen["parent"] = temp.parent
            seen["mode"] = temp.stat().st_mode & 0o777
            temp.write_bytes(b"new")

        atomic_write(target, writer)
        assert target.read_bytes() == b"new"
        assert seen["parent"] == tmp_path
        assert seen["mode"] == 0o644
        assert target.stat().st_mode & 0o777 == 0o644
        assert [entry.name for entry in tmp_path.iterdir()] == ["out.bin"]

    def test_new_target_gets_private_mode(self, tmp_path: Path):
        target = tmp_path / "new.bin"
        seen: dict[str, int] = {}

        def writer(temp: Path) -> None:
            seen["mode"] = temp.stat().st_mode & 0o777
            temp.write_bytes(b"data")

        atomic_write(target, writer)
        assert seen["mode"] == 0o600
        assert target.stat().st_mode & 0o777 == 0o600

    def test_expected_stat_mismatch_leaves_target(self, tmp_path: Path):
        target = tmp_path / "out.bin"
        target.write_bytes(b"old")
        expected = target.stat()
        target.write_bytes(b"changed externally")

        with pytest.raises(AppError, match="changed during the operation"):
            atomic_replace(
                target,
                lambda temp: temp.write_bytes(b"new"),
                expected_stat=expected,
            )
        assert target.read_bytes() == b"changed externally"
        assert [entry.name for entry in tmp_path.iterdir()] == ["out.bin"]

    def test_failure_keeps_original_and_cleans_up(self, tmp_path: Path):
        target = tmp_path / "out.bin"
        target.write_bytes(b"old")

        def writer(temp: Path) -> None:
            temp.write_bytes(b"partial")
            raise RuntimeError("boom")

        with pytest.raises(RuntimeError, match="boom"):
            atomic_write(target, writer)
        assert target.read_bytes() == b"old"
        assert [entry.name for entry in tmp_path.iterdir()] == ["out.bin"]

    def test_disk_full_during_write_keeps_original(self, tmp_path: Path):
        target = tmp_path / "out.bin"
        target.write_bytes(b"old")

        def writer(temp: Path) -> None:
            temp.write_bytes(b"partial")
            raise OSError(errno.ENOSPC, "No space left on device")

        with pytest.raises(OSError):
            atomic_write(target, writer)
        assert target.read_bytes() == b"old"
        assert [entry.name for entry in tmp_path.iterdir()] == ["out.bin"]

    def test_failed_rename_keeps_original_and_cleans_up(
        self, tmp_path: Path, monkeypatch
    ):
        target = tmp_path / "out.bin"
        target.write_bytes(b"old")

        def fail_replace(source, destination):
            raise OSError(errno.ENOSPC, "No space left on device")

        monkeypatch.setattr("calpdf.common.os.replace", fail_replace)

        with pytest.raises(OSError):
            atomic_write(target, lambda temp: temp.write_bytes(b"new"))
        assert target.read_bytes() == b"old"
        assert [entry.name for entry in tmp_path.iterdir()] == ["out.bin"]

    def test_creates_missing_target(self, tmp_path: Path):
        target = tmp_path / "new.bin"
        atomic_write(target, lambda temp: temp.write_bytes(b"data"))
        assert target.read_bytes() == b"data"


class TestLockedPath:
    def test_creates_lock_file_outside_the_document_tree(self, tmp_path: Path):
        target = tmp_path / "book.pdf"
        with locked_path(target) as lock_file:
            assert lock_file == lock_file_for(target)
            assert lock_file.parent.name == "calpdf-locks"
            assert lock_file.parent.parent == Path(os.environ["XDG_RUNTIME_DIR"])
            assert lock_file.name != "book.pdf.lock"
            assert lock_file.is_file()
        assert lock_file.is_file()
        lock_file.unlink(missing_ok=True)

    def test_falls_back_to_a_temp_directory(self, tmp_path: Path, monkeypatch):
        monkeypatch.delenv("XDG_RUNTIME_DIR", raising=False)
        target = tmp_path / "book.pdf"

        with locked_path(target) as lock_file:
            assert lock_file.parent == Path(tempfile.gettempdir()) / (
                f"calpdf-locks-{os.getuid()}"
            )
            assert lock_file.is_file()

        lock_file.unlink(missing_ok=True)

    def test_excludes_second_writer(self, tmp_path: Path):
        target = tmp_path / "book.pdf"
        lock_file = lock_file_for(target)
        entered = threading.Event()
        release = threading.Event()

        def holder() -> None:
            with locked_path(target):
                entered.set()
                release.wait(5)

        thread = threading.Thread(target=holder)
        thread.start()
        try:
            assert entered.wait(5)
            descriptor = os.open(lock_file, os.O_RDWR)
            try:
                with pytest.raises(BlockingIOError):
                    fcntl.flock(descriptor, fcntl.LOCK_EX | fcntl.LOCK_NB)
            finally:
                os.close(descriptor)
        finally:
            release.set()
            thread.join()
        lock_file.unlink(missing_ok=True)

    def test_lock_is_released_after_block(self, tmp_path: Path):
        target = tmp_path / "book.pdf"
        with locked_path(target):
            pass
        with locked_path(target):
            pass
        lock_file_for(target).unlink(missing_ok=True)


class TestRequireTool:
    def test_missing(self, monkeypatch):
        monkeypatch.setattr("calpdf.common.shutil.which", lambda name: None)
        with pytest.raises(ToolMissingError, match="not found on PATH"):
            require_tool("no-such-tool")

    def test_found(self, monkeypatch):
        monkeypatch.setattr(
            "calpdf.common.shutil.which", lambda name: f"/usr/bin/{name}"
        )
        assert require_tool("qpdf") == "/usr/bin/qpdf"


class TestLockedPaths:
    def test_deduplicates_and_sorts(self, tmp_path: Path):
        first = tmp_path / "b.pdf"
        second = tmp_path / "a.pdf"

        with locked_paths(first, second, first) as locked:
            assert locked == (second.resolve(), first.resolve())
        for path in (first, second):
            lock_file_for(path).unlink(missing_ok=True)

    def test_symlink_and_target_share_one_lock(self, tmp_path: Path):
        real = tmp_path / "real.pdf"
        real.write_bytes(b"x")
        link = tmp_path / "link.pdf"
        link.symlink_to(real)

        with locked_paths(link, real) as locked:
            assert locked == (real.resolve(),)
        lock_file_for(real).unlink(missing_ok=True)

    def test_opposite_orders_do_not_deadlock(self, tmp_path: Path):
        first = tmp_path / "a.pdf"
        second = tmp_path / "b.pdf"
        barrier = threading.Barrier(2)
        entered: list[int] = []

        def worker(order: tuple[Path, Path]) -> None:
            barrier.wait(5)
            with locked_paths(*order):
                entered.append(1)

        threads = [
            threading.Thread(target=worker, args=((first, second),)),
            threading.Thread(target=worker, args=((second, first),)),
        ]
        for thread in threads:
            thread.start()
        for thread in threads:
            thread.join(timeout=10)

        assert not any(thread.is_alive() for thread in threads)
        assert len(entered) == 2
        for path in (first, second):
            lock_file_for(path).unlink(missing_ok=True)


class TestRequireAbsentOutput:
    def test_allows_a_missing_path(self, tmp_path: Path):
        require_absent_output(tmp_path / "new.pdf", overwrite=False)

    def test_allows_an_existing_path_with_overwrite(self, tmp_path: Path):
        existing = tmp_path / "old.pdf"
        existing.write_bytes(b"x")
        require_absent_output(existing, overwrite=True)

    def test_refuses_an_existing_path(self, tmp_path: Path):
        existing = tmp_path / "old.pdf"
        existing.write_bytes(b"x")
        with pytest.raises(AppError) as excinfo:
            require_absent_output(existing, overwrite=False)
        assert excinfo.value.code == "CALPDF-E007"
        assert excinfo.value.detail == {
            "path": str(existing),
            "overwrite": False,
            "reason": "exists",
        }
        assert "--overwrite" in str(excinfo.value)


class TestRunTool:
    def test_returns_stdout_and_stderr(self):
        stdout, stderr = run_tool(
            sys.executable,
            ["-c", "import sys; print('out'); print('err', file=sys.stderr)"],
        )
        assert stdout == "out\n"
        assert stderr == "err\n"

    def test_failing_tool_carries_exit_code(self):
        with pytest.raises(ToolFailedError) as excinfo:
            run_tool(sys.executable, ["-c", "import sys; sys.exit(3)"])
        assert excinfo.value.exit_code == 3
        assert "3" in str(excinfo.value)

    def test_missing_tool(self):
        with pytest.raises(ToolMissingError, match="not found on PATH"):
            run_tool("definitely-not-a-real-tool-xyz")

    def test_timeout(self):
        with pytest.raises(ToolFailedError) as excinfo:
            run_tool(
                sys.executable,
                ["-c", "import time; time.sleep(5)"],
                timeout=0.2,
            )
        assert excinfo.value.timed_out is True
        assert "timed out" in str(excinfo.value)


class TestFormatPageRange:
    def test_empty(self):
        assert format_page_range([]) == ""

    def test_single(self):
        assert format_page_range([4]) == "4"

    def test_consecutive(self):
        assert format_page_range([1, 2, 3]) == "1-3"

    def test_sorted_deduplicated_and_grouped(self):
        assert format_page_range([8, 7, 1, 2, 3, 5, 8]) == "1-3,5,7-8"

    def test_accepts_range_object(self):
        assert format_page_range(range(2, 6)) == "2-5"

    def test_rejects_zero(self):
        with pytest.raises(AppError, match="start at 1"):
            format_page_range([0, 1])
