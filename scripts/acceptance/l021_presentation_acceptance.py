#!/usr/bin/env python3
"""Run the exact-package L021 presentation gate without taking foreground focus."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import shutil
import stat
import struct
import subprocess
import sys
import tarfile
import time
import zlib
from pathlib import Path
from typing import Any

import l004_wayland_acceptance as support


FIXTURE_SENTINELS = ("ZenPDF presentation page one", "ZenPDF presentation page two")
MAX_FIXTURE_BYTES = 32 * 1024
MAX_PACKAGE_BYTES = 64 * 1024 * 1024
MAX_SCREENSHOT_BYTES = 8 * 1024 * 1024
WINDOWED_SIZE = (900, 620)


def raw_pdf(objects: list[bytes]) -> bytes:
    payload = bytearray(b"%PDF-1.7\n%\xe2\xe3\xcf\xd3\n")
    offsets = [0]
    for number, body in enumerate(objects, 1):
        offsets.append(len(payload))
        payload.extend(f"{number} 0 obj\n".encode("ascii"))
        payload.extend(body)
        payload.extend(b"\nendobj\n")
    xref = len(payload)
    payload.extend(f"xref\n0 {len(objects) + 1}\n".encode("ascii"))
    payload.extend(b"0000000000 65535 f \n")
    for offset in offsets[1:]:
        payload.extend(f"{offset:010d} 00000 n \n".encode("ascii"))
    payload.extend(
        f"trailer\n<< /Size {len(objects) + 1} /Root 1 0 R >>\n"
        f"startxref\n{xref}\n%%EOF\n".encode("ascii")
    )
    return bytes(payload)


def fixture_bytes() -> bytes:
    first = b"BT /F1 24 Tf 72 700 Td (ZenPDF presentation page one) Tj ET"
    second = b"BT /F1 24 Tf 72 700 Td (ZenPDF presentation page two) Tj ET"
    return raw_pdf([
        b"<< /Type /Catalog /Pages 2 0 R >>",
        b"<< /Type /Pages /Kids [3 0 R 4 0 R] /Count 2 >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 7 0 R >> >> /Contents 5 0 R >>",
        b"<< /Type /Page /Parent 2 0 R /MediaBox [0 0 612 792] "
        b"/Resources << /Font << /F1 7 0 R >> >> /Contents 6 0 R >>",
        b"<< /Length " + str(len(first)).encode("ascii") + b" >>\nstream\n"
        + first + b"\nendstream",
        b"<< /Length " + str(len(second)).encode("ascii") + b" >>\nstream\n"
        + second + b"\nendstream",
        b"<< /Type /Font /Subtype /Type1 /BaseFont /Helvetica >>",
    ])


def create_fixture(path: Path) -> dict[str, Any]:
    payload = fixture_bytes()
    support.check(len(payload) <= MAX_FIXTURE_BYTES, "presentation fixture exceeded 32 KiB")
    support.write_private(path, payload)
    value = path.lstat()
    support.check(stat.S_ISREG(value.st_mode), "presentation fixture is not regular")
    support.check(value.st_uid == os.geteuid(), "presentation fixture has the wrong owner")
    support.check(stat.S_IMODE(value.st_mode) == 0o600, "presentation fixture is not private")
    support.command(["qpdf", "--check", str(path)])
    info = support.command(["pdfinfo", str(path)]).stdout.decode("utf-8", "replace")
    support.check("Pages:           2" in info, "Poppler did not report two fixture pages")
    support.check("Encrypted:       no" in info, "fixture unexpectedly became encrypted")
    text = support.command(["pdftotext", str(path), "-"]).stdout.decode("utf-8", "replace")
    for sentinel in FIXTURE_SENTINELS:
        support.check(sentinel in text, f"Poppler did not extract {sentinel!r}")
    return {
        "bytes": len(payload),
        "sha256": support.sha256(path),
        "pages": 2,
        "qpdf_check": "pass",
        "poppler_info": "pass",
        "poppler_text": "pass",
    }


def atspi_node(pid: int, role: str, name: str) -> Any:
    matches = [
        node for node in support.descendants(support.find_application(pid))
        if node.get_role_name() == role and node.get_name() == name
    ]
    support.check(len(matches) == 1, f"AT-SPI {role} {name!r} is missing or ambiguous")
    return matches[0]


def page_value(pid: int) -> int:
    node = atspi_node(pid, "spin button", "Current page")
    interface = node.get_value_iface()
    support.check(interface is not None, "Current page has no AT-SPI value interface")
    return round(interface.get_current_value())


def wait_for_page(pid: int, expected: int) -> int:
    return support.wait_until(
        lambda: expected if page_value(pid) == expected else None,
        f"presentation navigation did not reach page {expected}",
    )


def presentation_semantics(pid: int) -> dict[str, Any]:
    node = atspi_node(pid, "menu item", "Presentation mode")
    action = node.get_action_iface()
    support.check(action.get_n_actions() >= 1, "Presentation mode is not actionable")
    return {
        "role": node.get_role_name(),
        "name": node.get_name(),
        "actions": action.get_n_actions(),
    }


def nested_window_matches(value: dict[str, Any], expected_size: tuple[int, int]) -> bool:
    if not value["showing"] or not value["visible"]:
        return False
    return (value["width"], value["height"]) == expected_size


def wait_for_nested_window(
    pid: int,
    *,
    expected_size: tuple[int, int],
    state: str,
) -> dict[str, Any]:
    def expected() -> dict[str, Any] | None:
        value = support.atspi_window_state(pid)
        return value if nested_window_matches(value, expected_size) else None

    return support.wait_until(expected, f"nested presentation did not become {state}")


def png_record(path: Path) -> dict[str, Any]:
    os.chmod(path, 0o600)
    data = path.read_bytes()
    support.check(len(data) <= MAX_SCREENSHOT_BYTES, "nested screenshot exceeded 8 MiB")
    support.check(data[:8] == b"\x89PNG\r\n\x1a\n", "nested screenshot is not PNG")
    offset = 8
    chunks: list[tuple[bytes, bytes]] = []
    while offset < len(data):
        support.check(offset + 12 <= len(data), "nested screenshot has a truncated PNG chunk")
        length = struct.unpack(">I", data[offset:offset + 4])[0]
        support.check(length <= MAX_SCREENSHOT_BYTES, "nested screenshot PNG chunk is oversized")
        end = offset + 12 + length
        support.check(end <= len(data), "nested screenshot has a truncated PNG payload")
        kind = data[offset + 4:offset + 8]
        payload = data[offset + 8:offset + 8 + length]
        expected_crc = struct.unpack(">I", data[offset + 8 + length:end])[0]
        actual_crc = zlib.crc32(kind + payload) & 0xFFFFFFFF
        support.check(actual_crc == expected_crc, "nested screenshot PNG CRC failed")
        chunks.append((kind, payload))
        offset = end
        if kind == b"IEND":
            break
    support.check(offset == len(data), "nested screenshot has data after PNG IEND")
    support.check(chunks and chunks[0][0] == b"IHDR", "nested screenshot has no leading IHDR")
    support.check(len(chunks[0][1]) == 13, "nested screenshot has an invalid IHDR")
    support.check(chunks[-1] == (b"IEND", b""), "nested screenshot has no terminal IEND")
    width, height, bit_depth, color_type, compression, filtering, interlace = struct.unpack(
        ">IIBBBBB", chunks[0][1]
    )
    support.check((width, height) == support.NESTED_SIZE, "nested screenshot has wrong dimensions")
    support.check(
        (bit_depth, color_type, compression, filtering, interlace) in {
            (8, 2, 0, 0, 0),
            (8, 6, 0, 0, 0),
        },
        "nested screenshot uses an unsupported PNG encoding",
    )
    compressed = b"".join(payload for kind, payload in chunks if kind == b"IDAT")
    support.check(bool(compressed), "nested screenshot has no PNG image data")
    channels = 3 if color_type == 2 else 4
    expected_bytes = height * (1 + width * channels)
    decoder = zlib.decompressobj()
    pixels = decoder.decompress(compressed, expected_bytes + 1)
    support.check(len(pixels) <= expected_bytes, "nested screenshot decoded beyond its dimensions")
    support.check(not decoder.unconsumed_tail, "nested screenshot PNG stream exceeds its dimensions")
    pixels += decoder.flush(expected_bytes + 1 - len(pixels))
    support.check(decoder.eof and not decoder.unused_data, "nested screenshot PNG stream is incomplete")
    support.check(len(pixels) == expected_bytes, "nested screenshot has wrong decoded byte count")
    stride = 1 + width * channels
    support.check(
        all(pixels[row * stride] <= 4 for row in range(height)),
        "nested screenshot has an invalid PNG row filter",
    )
    return {
        "bytes": len(data),
        "width": width,
        "height": height,
        "sha256": support.sha256(path),
    }


def package_payload_members(members: list[str]) -> list[str]:
    payload = []
    for member in members:
        normalized = member.removesuffix("/")
        if not normalized or normalized in {".BUILDINFO", ".MTREE", ".PKGINFO"}:
            continue
        path = Path(normalized)
        support.check(
            not path.is_absolute() and ".." not in path.parts and path.parts[0] == "usr",
            "package manifest contains an unsafe payload path",
        )
        payload.append(normalized)
    support.check(len(payload) == len(set(payload)), "package manifest contains duplicate payload paths")
    return payload


def package_record(archive: Path, expected_sha256: str) -> dict[str, Any]:
    value = archive.lstat()
    support.check(stat.S_ISREG(value.st_mode), "reviewed package archive is not regular")
    support.check(value.st_size <= MAX_PACKAGE_BYTES, "reviewed package archive exceeded 64 MiB")
    support.check(support.sha256(archive) == expected_sha256, "reviewed package archive hash mismatch")
    with tarfile.open(archive, "r:*") as package:
        members = package.getmembers()
        encoded_names = "\n".join(member.name for member in members).encode("utf-8")
        support.check(len(encoded_names) <= support.MAX_CAPTURE_BYTES, "package manifest exceeded 64 KiB")
        payload = package_payload_members([member.name for member in members])
        payload_members = {
            member.name.removesuffix("/"): member
            for member in members
            if member.name.removesuffix("/") in payload
        }
        support.check(len(payload_members) == len(payload), "package payload metadata is ambiguous")
        support.check(
            sum(member.size for member in payload_members.values()) <= MAX_PACKAGE_BYTES,
            "reviewed package payload exceeded 64 MiB",
        )
    installed_lines = support.command(["pacman", "-Qlq", "zenpdf-git"]).stdout
    support.check(len(installed_lines) <= support.MAX_CAPTURE_BYTES, "installed manifest exceeded 64 KiB")
    installed_members = {
        line.decode("utf-8", "strict").removeprefix("/").removesuffix("/")
        for line in installed_lines.splitlines()
    }
    support.check(set(payload) == installed_members, "installed files do not match reviewed package manifest")

    records: dict[str, dict[str, Any]] = {}
    with tarfile.open(archive, "r:*") as package:
        for member in sorted(payload):
            archived = package.getmember(member)
            installed_path = Path("/") / member
            installed_value = installed_path.lstat()
            archived_type = (
                stat.S_IFREG if archived.isfile() else
                stat.S_IFDIR if archived.isdir() else
                stat.S_IFLNK if archived.issym() else 0
            )
            support.check(archived_type != 0, f"unsupported package payload type for {member}")
            support.check(
                archived_type == stat.S_IFMT(installed_value.st_mode),
                f"installed payload type differs for {member}",
            )
            support.check(
                archived.mode == stat.S_IMODE(installed_value.st_mode),
                f"installed payload mode differs for {member}",
            )
            record: dict[str, Any] = {"mode": f"{stat.S_IMODE(installed_value.st_mode):04o}"}
            if archived.isfile():
                support.check(archived.size == installed_value.st_size, f"installed size differs for {member}")
                extracted = package.extractfile(archived)
                support.check(extracted is not None, f"package payload is unreadable for {member}")
                digest = hashlib.sha256()
                extracted_bytes = 0
                for chunk in iter(lambda: extracted.read(1024 * 1024), b""):
                    extracted_bytes += len(chunk)
                    support.check(extracted_bytes <= archived.size, f"package payload expanded for {member}")
                    digest.update(chunk)
                support.check(extracted_bytes == archived.size, f"package payload truncated for {member}")
                archived_hash = digest.hexdigest()
                support.check(archived_hash == support.sha256(installed_path), f"installed bytes differ for {member}")
                record.update({"bytes": archived.size, "sha256": archived_hash})
            elif archived.issym():
                target = archived.linkname
                support.check(target == os.readlink(installed_path), f"installed link differs for {member}")
                record["target_sha256"] = hashlib.sha256(target.encode()).hexdigest()
            records[f"/{member}"] = record
    return {
        "archive_bytes": value.st_size,
        "archive_sha256": expected_sha256,
        "payload_entries": len(payload),
        "payload": records,
    }


def capture_nested(nested: support.NestedWayland, case_root: Path) -> dict[str, Any]:
    screenshots = case_root / "screenshots"
    screenshots.mkdir(mode=0o700)
    result = subprocess.run(
        ["weston-screenshooter", "--verbose"],
        cwd=screenshots,
        env=nested.environment(case_root),
        stdin=subprocess.DEVNULL,
        stdout=subprocess.PIPE,
        stderr=subprocess.PIPE,
        timeout=8,
    )
    support.check(result.returncode == 0, "nested screenshot capture failed")
    support.check(
        len(result.stdout) + len(result.stderr) <= support.MAX_CAPTURE_BYTES,
        "nested screenshot diagnostics exceeded 64 KiB",
    )
    matches = list(screenshots.glob("wayland-screenshot-*.png"))
    support.check(len(matches) == 1, "nested screenshot is missing or ambiguous")
    return png_record(matches[0])


def run_nested(executable: Path, root: Path) -> dict[str, Any]:
    root.mkdir(mode=0o700)
    fixture = root / "presentation.pdf"
    fixture_record = create_fixture(fixture)
    source_identity = support.identity(fixture)
    nested = support.NestedWayland(root, debug=True)
    try:
        process, capture = support.launch_nested(
            executable,
            root,
            "output.log",
            nested,
            (str(fixture),),
        )
        initial = wait_for_nested_window(
            process.pid,
            expected_size=WINDOWED_SIZE,
            state="the initial 900x620 window",
        )
        support.check(wait_for_page(process.pid, 1) == 1, "fixture did not open on page one")
        semantics = presentation_semantics(process.pid)
        support.activate(support.atspi_action(process.pid, "Presentation mode"))
        fullscreen = wait_for_nested_window(
            process.pid,
            expected_size=support.NESTED_SIZE,
            state="1280x720 fullscreen",
        )
        time.sleep(0.2)
        screenshot = capture_nested(nested, root)
        support.activate(support.atspi_action(process.pid, "Presentation mode"))
        restored = wait_for_nested_window(
            process.pid,
            expected_size=WINDOWED_SIZE,
            state="the original 900x620 window dimensions",
        )
        support.quit_nested(process.pid)
        support.check(
            support.wait_for_nested_exit(process, capture) == 0,
            "nested presentation did not exit cleanly",
        )
    except BaseException:
        support.cleanup_active_runs()
        raise
    finally:
        nested.close()
    support.check(support.identity(fixture) == source_identity, "nested source identity changed")
    support.check(support.sha256(fixture) == fixture_record["sha256"], "nested source bytes changed")
    return {
        "fixture": fixture_record,
        "initial_frame": initial,
        "presentation_action": semantics,
        "fullscreen_frame": fullscreen,
        "restored_frame": restored,
        "screenshot": screenshot,
        "source_preserved": True,
        "output": support.bounded_capture(root, "output.log"),
    }


def visible_workspace_identity() -> tuple[tuple[Any, ...], ...]:
    monitors = json.loads(support.command(["hyprctl", "monitors", "all", "-j"]).stdout)
    return tuple(sorted(
        (
            monitor.get("name"),
            monitor.get("focused"),
            (monitor.get("activeWorkspace") or {}).get("id"),
            (monitor.get("activeWorkspace") or {}).get("name"),
            (monitor.get("specialWorkspace") or {}).get("id"),
            (monitor.get("specialWorkspace") or {}).get("name"),
        )
        for monitor in monitors
        if monitor.get("disabled") is not True
    ))


def main() -> int:
    parser = argparse.ArgumentParser()
    parser.add_argument("--work-root", required=True)
    parser.add_argument("--expected-sha256", required=True)
    parser.add_argument("--package-archive", required=True)
    parser.add_argument("--expected-package-sha256", required=True)
    parser.add_argument("--expected-package-version", required=True)
    parser.add_argument("--output", required=True)
    arguments = parser.parse_args()

    support.check(os.environ.get("XDG_SESSION_TYPE") == "wayland", "a real Wayland session is required")
    support.check(bool(os.environ.get("WAYLAND_DISPLAY")), "WAYLAND_DISPLAY is required")
    for program in (
        "hyprctl", "omarchy", "pacman", "pdfinfo", "pdftotext", "qpdf", "weston",
        "weston-screenshooter",
    ):
        support.check(shutil.which(program) is not None, f"{program} is required")
    executable = Path("/usr/bin/zenpdf")
    support.check(executable.is_file(), "installed /usr/bin/zenpdf is required")
    support.check(support.sha256(executable) == arguments.expected_sha256, "executable hash mismatch")
    package_archive = Path(arguments.package_archive)
    support.check(package_archive.is_absolute(), "reviewed package archive path must be absolute")
    support.check(
        len(arguments.expected_package_sha256) == 64 and
        all(character in "0123456789abcdef" for character in arguments.expected_package_sha256),
        "expected package SHA-256 is invalid",
    )
    installed = support.command(["pacman", "-Q", "zenpdf-git"]).stdout.decode().strip()
    support.check(
        installed == f"zenpdf-git {arguments.expected_package_version}",
        "package version mismatch",
    )
    integrity = support.command(["pacman", "-Qkk", "zenpdf-git"]).stdout.decode().splitlines()
    support.check(
        integrity and integrity[-1] == "zenpdf-git: 12 total files, 0 altered files",
        "installed package integrity failed",
    )
    support.check(not support.zenpdf_processes(), "acceptance requires no existing ZenPDF process")

    work_root = Path(arguments.work_root)
    support.check(work_root.is_absolute(), "work root must be absolute")
    work_root.mkdir(mode=0o700)
    support.check(not any(work_root.iterdir()), "work root must be empty")
    output = Path(arguments.output)
    support.check(output.is_absolute() and output.parent == work_root, "invalid output path")

    result: dict[str, Any] = {
        "schema": 1,
        "package": {
            "version": arguments.expected_package_version,
            "executable_sha256": arguments.expected_sha256,
            "integrity": "12 files, 0 altered",
            "reviewed_archive": package_record(package_archive, arguments.expected_package_sha256),
        },
        "platform": {
            "session": "wayland",
            "hyprland": support.command(["hyprctl", "version"]).stdout.decode().splitlines()[0],
            "nested_wayland": support.command(["weston", "--version"]).stdout.decode().strip(),
            "launch": "headless nested Weston only",
            "omarchy": support.command(["omarchy", "version"]).stdout.decode().strip(),
        },
    }
    foreground = support.active_window_identity()
    workspaces = visible_workspace_identity()
    try:
        result["nested_compositor"] = run_nested(executable, work_root / "nested")
        result["installed_keyboard"] = {
            "status": "skipped",
            "reason": (
                "headless Weston exposes no virtual-keyboard protocol; the required background "
                "launcher suppresses fullscreen requests and focusing a host window is forbidden"
            ),
        }
        result["no_residual_process"] = not support.zenpdf_processes()
        support.check(result["no_residual_process"], "a ZenPDF process remains after acceptance")
        support.check(support.active_window_identity() == foreground, "acceptance changed foreground")
        support.check(visible_workspace_identity() == workspaces, "acceptance changed visible workspaces")
        result["foreground_preserved"] = True
        result["visible_workspaces_preserved"] = True
    except BaseException:
        support.cleanup_active_runs()
        raise

    payload = (json.dumps(result, indent=2, sort_keys=True) + "\n").encode("utf-8")
    descriptor = os.open(output, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    try:
        os.write(descriptor, payload)
        os.fsync(descriptor)
    finally:
        os.close(descriptor)
    sys.stdout.buffer.write(payload)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
