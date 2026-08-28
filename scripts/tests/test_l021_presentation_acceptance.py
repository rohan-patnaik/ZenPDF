from __future__ import annotations

import hashlib
import importlib.util
import json
import stat
import struct
import sys
import tempfile
import unittest
import zlib
from pathlib import Path
from unittest import mock


ROOT = Path(__file__).resolve().parents[2]
ACCEPTANCE = ROOT / "scripts" / "acceptance"
sys.path.insert(0, str(ACCEPTANCE))
SPEC = importlib.util.spec_from_file_location(
    "l021_presentation_acceptance",
    ACCEPTANCE / "l021_presentation_acceptance.py",
)
assert SPEC is not None and SPEC.loader is not None
MODULE = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(MODULE)


def png_bytes(width: int = 1280, height: int = 720) -> bytes:
    def chunk(kind: bytes, payload: bytes) -> bytes:
        return (
            struct.pack(">I", len(payload))
            + kind
            + payload
            + struct.pack(">I", zlib.crc32(kind + payload) & 0xFFFFFFFF)
        )

    header = struct.pack(">IIBBBBB", width, height, 8, 2, 0, 0, 0)
    pixels = b"".join(b"\0" + b"\xff\xff\xff" * width for _ in range(height))
    return b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", header) + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b"")


class L021PresentationAcceptanceTest(unittest.TestCase):
    def test_fixture_is_small_deterministic_two_page_pdf(self) -> None:
        first = MODULE.fixture_bytes()
        second = MODULE.fixture_bytes()
        self.assertEqual(first, second)
        self.assertLessEqual(len(first), MODULE.MAX_FIXTURE_BYTES)
        self.assertTrue(first.startswith(b"%PDF-1.7\n"))
        self.assertTrue(first.endswith(b"%%EOF\n"))
        self.assertIn(b"/Count 2", first)
        for sentinel in MODULE.FIXTURE_SENTINELS:
            self.assertIn(sentinel.encode("ascii"), first)

    def test_create_fixture_requires_independent_validation(self) -> None:
        calls: list[list[str]] = []

        def command(argv: list[str], timeout: float = 10.0):
            del timeout
            calls.append(argv)
            if argv[0] == "pdfinfo":
                output = b"Pages:           2\nEncrypted:       no\n"
            elif argv[0] == "pdftotext":
                output = b"ZenPDF presentation page one\nZenPDF presentation page two\n"
            else:
                output = b""
            return mock.Mock(stdout=output, stderr=b"", returncode=0)

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "fixture.pdf"
            with mock.patch.object(MODULE.support, "command", side_effect=command):
                record = MODULE.create_fixture(path)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(record["pages"], 2)
            self.assertEqual(record["sha256"], hashlib.sha256(path.read_bytes()).hexdigest())
        self.assertEqual([call[0] for call in calls], ["qpdf", "pdfinfo", "pdftotext"])

    def test_png_record_requires_exact_nested_dimensions(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "shot.png"
            path.write_bytes(png_bytes())
            record = MODULE.png_record(path)
            self.assertEqual((record["width"], record["height"]), (1280, 720))
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            path.write_bytes(png_bytes(width=1279))
            with self.assertRaisesRegex(AssertionError, "wrong dimensions"):
                MODULE.png_record(path)

    def test_png_record_rejects_truncated_and_bad_crc_data(self) -> None:
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "shot.png"
            payload = png_bytes()
            path.write_bytes(payload[:-1])
            with self.assertRaisesRegex(AssertionError, "truncated|IEND"):
                MODULE.png_record(path)
            corrupted = bytearray(payload)
            corrupted[-5] ^= 1
            path.write_bytes(corrupted)
            with self.assertRaisesRegex(AssertionError, "CRC"):
                MODULE.png_record(path)

    def test_package_manifest_rejects_unsafe_or_duplicate_payload(self) -> None:
        self.assertEqual(
            MODULE.package_payload_members([".PKGINFO", "usr/", "usr/bin/", "usr/bin/zenpdf"]),
            ["usr", "usr/bin", "usr/bin/zenpdf"],
        )
        for members in (["../escape"], ["etc/passwd"], ["usr/bin/zenpdf", "usr/bin/zenpdf"]):
            with self.subTest(members=members), self.assertRaises(AssertionError):
                MODULE.package_payload_members(members)

    def test_nested_window_rejects_inexact_initial_dimensions(self) -> None:
        frame = {"x": 0, "y": 0, "width": 900, "height": 620, "showing": True, "visible": True}
        self.assertTrue(MODULE.nested_window_matches(frame, MODULE.WINDOWED_SIZE))
        for wrong_size in ((1, 1), (1280, 719), (899, 620), (900, 619)):
            with self.subTest(wrong_size=wrong_size):
                changed = frame | {"width": wrong_size[0], "height": wrong_size[1]}
                self.assertFalse(MODULE.nested_window_matches(changed, MODULE.WINDOWED_SIZE))

    def test_nested_window_requires_visible_restored_dimensions(self) -> None:
        frame = {"x": 7, "y": 11, "width": 900, "height": 620, "showing": True, "visible": True}
        self.assertTrue(MODULE.nested_window_matches(frame, MODULE.WINDOWED_SIZE))
        self.assertFalse(MODULE.nested_window_matches(frame | {"width": 899}, MODULE.WINDOWED_SIZE))
        self.assertFalse(MODULE.nested_window_matches(frame | {"visible": False}, MODULE.WINDOWED_SIZE))

    def test_visible_workspace_identity_is_stable_and_sorted(self) -> None:
        monitors = [
            {
                "name": "eDP-1",
                "focused": False,
                "disabled": False,
                "activeWorkspace": {"id": 2, "name": "2"},
                "specialWorkspace": {"id": 0, "name": ""},
            },
            {
                "name": "DP-1",
                "focused": True,
                "disabled": False,
                "activeWorkspace": {"id": 1, "name": "1"},
                "specialWorkspace": {"id": 0, "name": ""},
            },
        ]
        result = mock.Mock(stdout=json.dumps(monitors).encode("utf-8"))
        with mock.patch.object(MODULE.support, "command", return_value=result):
            identity = MODULE.visible_workspace_identity()
        self.assertEqual(identity[0][0], "DP-1")
        self.assertEqual(identity[1][0], "eDP-1")


if __name__ == "__main__":
    unittest.main()
