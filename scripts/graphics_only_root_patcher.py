#!/usr/bin/env python3
"""Experimental local OCLP 2.5.1 launcher for MacBookAir7,2 / Sequoia 24H350.

Uses the official source and the installed, original OCLP support payload.
Excludes Modern Wireless in this process only; never edits the EFI or app.
--check-source and --preview make no system-volume changes. --apply needs sudo
and an explicit interactive confirmation. Not an official Dortania build.
"""
from __future__ import annotations

import argparse
import hashlib
import logging
import os
from pathlib import Path
import plistlib
import subprocess
import sys

VERSION = "2.5.1"
BUILD = "24H350"
MODEL = "MacBookAir7,2"
SIMPLEBCM = "cn.laobamac.SimpleBCM"
EXPECTED = {"Intel Broadwell", "Monterey GVA", "Monterey OpenCL", "PCIe FaceTime Camera"}
APP = Path("/Applications/OpenCore-Patcher.app/Contents")
ROOT_METADATA = Path("/System/Library/CoreServices/OpenCore-Legacy-Patcher.plist")
SOURCE_HASHES = {
    "opencore_legacy_patcher/sys_patch/patchsets/detect.py": "f3816a2e370ca2bd67ae931c26fdc903f79f6532",
    "opencore_legacy_patcher/sys_patch/patchsets/hardware/networking/modern_wireless.py": "cfe1065ad0e1caf182097aba74fe18f295678441",
    "opencore_legacy_patcher/sys_patch/sys_patch.py": "d92544778cba207baa462b1650a6a9a5742d284d",
    "opencore_legacy_patcher/support/subprocess_wrapper.py": "c3ea354d3fcc6ab6f689b3b6c696ce1fea6d3b8c",
    "opencore_legacy_patcher/constants.py": "8978b59a9ef5f3a3e7354f8bff8358084c6cf58a",
}


def stop(message):
    raise SystemExit(f"STOP: {message}")


def git_blob_hash(path):
    data = path.read_bytes()
    return hashlib.sha1(f"blob {len(data)}\0".encode() + data).hexdigest()


def verify_source(source):
    for name, expected in SOURCE_HASHES.items():
        target = source / name
        if not target.is_file() or git_blob_hash(target) != expected:
            stop(f"Official 2.5.1 source verification failed: {target}")
    if not (source / "payloads").is_dir():
        stop("The source payloads directory is missing.")
    try:
        info = plistlib.loads((APP / "Info.plist").read_bytes())
    except OSError as exc:
        stop(f"Installed OCLP app not accessible: {exc}")
    if info.get("CFBundleShortVersionString") != VERSION:
        stop("Installed OCLP must be version 2.5.1 to use its support payload.")
    dmg = APP / "Resources/Universal-Binaries.dmg"
    if not dmg.is_file() or dmg.stat().st_size < 100_000_000:
        stop("The original OCLP graphics support disk image is missing.")
    print("Verified five critical source files against official OCLP 2.5.1 Git blob hashes.")
    print(f"Official installed support image: {dmg}")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    modes = parser.add_mutually_exclusive_group(required=True)
    modes.add_argument("--check-source", action="store_true")
    modes.add_argument("--preview", action="store_true")
    modes.add_argument("--apply", action="store_true")
    parser.add_argument("--source", type=Path, required=True, help="Extracted official OCLP 2.5.1 source tree")
    args = parser.parse_args()
    source = args.source.expanduser().resolve()
    verify_source(source)
    if args.check_source:
        return
    if sys.version_info[:2] != (3, 11):
        stop("Use Python 3.11 with the official OCLP requirements installed in a virtual environment.")
    if args.apply and os.geteuid() != 0:
        stop("Applying root patches requires explicit sudo. Run --preview first.")
    if args.preview and os.geteuid() == 0:
        stop("Run --preview without sudo.")
    if ROOT_METADATA.exists():
        stop("A root patch metadata file is present. Revert root patches and reboot before continuing.")

    sys.path.insert(0, str(source))
    os.chdir(source)
    try:
        from opencore_legacy_patcher import constants
        from opencore_legacy_patcher.detections import device_probe, os_probe
        from opencore_legacy_patcher.support import subprocess_wrapper, utilities
        from opencore_legacy_patcher.sys_patch import sys_patch
        from opencore_legacy_patcher.sys_patch.patchsets import HardwarePatchsetDetection, HardwarePatchsetSettings
        from opencore_legacy_patcher.sys_patch.patchsets.hardware.networking.modern_wireless import ModernWireless
    except ImportError as exc:
        stop(f"OCLP dependencies not installed: {exc}. Install requirements.txt in the Python 3.11 virtual environment.")

    logging.basicConfig(level=logging.INFO, format="%(message)s", stream=sys.stdout)
    c = constants.Constants()
    if c.patcher_version != VERSION:
        stop(f"Unexpected OCLP source version: {c.patcher_version}")
    probe = os_probe.OSProbe()
    c.detected_os = probe.detect_kernel_major()
    c.detected_os_minor = probe.detect_kernel_minor()
    c.detected_os_version = probe.detect_os_version()
    c.detected_os_build = probe.detect_os_build()
    c.computer = device_probe.Computer.probe()
    if c.computer.real_model != MODEL or c.detected_os != 24 or c.detected_os_build != BUILD:
        stop(f"Expected {MODEL}, macOS build {BUILD}; got {c.computer.real_model}, {c.detected_os_build}")
    c.original_path = APP / "Resources"
    c.current_path = source
    c.payload_path = source / "payloads"
    c.launcher_binary = sys.executable
    c.launcher_script = str(Path(__file__).resolve())
    c.cli_mode = True
    c.gui_mode = False
    # The official patcher installs its auto-patcher only for GUI builds.
    # Do not install or change the existing auto-patcher service.
    c.wxpython_variant = False
    c.recovery_status = utilities.check_recovery()
    c.commit_info = ("Local graphics-only 2.5.1", "Not applicable", "local:oclp-2.5.1-graphics-only-simplebcm")

    # Suppress only Modern Wireless detection in this process. Original
    # source files and the installed application remain untouched.
    ModernWireless.present = lambda self: False

    # Guard every detection pass, including the one inside start_patch().
    original_detect = HardwarePatchsetDetection._detect
    def checked_detect(self):
        original_detect(self)
        actual = set(self.patches)
        if actual != EXPECTED:
            stop(f"Unexpected patch set: {sorted(actual)}. Expected only {sorted(EXPECTED)}. Nothing applied by this detection pass.")
    HardwarePatchsetDetection._detect = checked_detect

    detection = HardwarePatchsetDetection(c)
    print(f"\nMachine: {c.computer.real_model}, {c.detected_os_version} ({c.detected_os_build})")
    print("\nExact selected root patch groups:")
    for group in detection.patches:
        print(f"  + {group}")
    print("  - Modern Wireless (excluded)")
    print("  - No other root patches permitted by this launcher")
    for key, value in detection.device_properties.items():
        if str(key).startswith(("Validation:", "Settings:")) and value:
            print(f"  {key}: {value}")
    if not detection.can_patch:
        detection.detailed_errors()
        stop("Official OCLP validation did not pass.")
    if detection.device_properties[HardwarePatchsetSettings.KERNEL_DEBUG_KIT_REQUIRED] or detection.device_properties[HardwarePatchsetSettings.METALLIB_SUPPORT_PKG_REQUIRED]:
        stop("Unexpected additional package requirement. Do not proceed.")
    loaded = utilities.check_kext_loaded(SIMPLEBCM)
    print(f"SimpleBCM loaded: {loaded or 'not independently confirmed'}")
    if args.preview:
        print("\nPREVIEW COMPLETE. No system-volume changes made. Send this output for review.")
        return
    if not loaded:
        stop("SimpleBCM was not confirmed loaded. Do not apply while booted from the stock EFI.")
    if c.recovery_status:
        stop("Do not run this in Recovery.")
    if (c.payload_path / "Universal-Binaries").exists():
        stop("An existing Universal-Binaries mount/folder is present. Close other patchers and inspect it first.")
    print("\nThis will modify the running macOS system volume, rebuild its kernel collection, and create a new APFS boot snapshot.")
    print("Back up important data and keep a tested recovery USB. Do not proceed if a macOS update is pending.")
    if input("Type APPLY GRAPHICS ONLY to continue: ").strip() != "APPLY GRAPHICS ONLY":
        stop("Cancelled; no root patches applied.")

    # The official signed privilege helper intentionally does not trust an
    # unsigned source process. Use the caller's explicit sudo privileges
    # instead, without modifying, re-signing, or weakening that helper.
    def already_root_run(*a, **kw):
        if os.geteuid() != 0:
            raise PermissionError("Explicit sudo required")
        if not a or not a[0] or not Path(a[0][0]).is_absolute():
            raise ValueError("Expected an absolute executable path")
        return subprocess.run(*a, **kw)
    subprocess_wrapper.run_as_root = already_root_run
    try:
        sys_patch.PatchSysVolume(c.computer.real_model, c, detection.device_properties).start_patch()
    finally:
        mount = c.payload_path / "Universal-Binaries"
        if os.path.ismount(mount):
            subprocess.run(["/usr/bin/hdiutil", "detach", str(mount)], check=False)
    if not c.root_patcher_succeeded:
        stop("OCLP did not report success. Do not reboot into a potentially incomplete patch without reviewing the log.")
    print("\nRoot patcher reported success. Reboot using the SAME verified SimpleBCM EFI.")
    print("Do not accept the stock OCLP wireless patch prompt.")


if __name__ == "__main__":
    main()
