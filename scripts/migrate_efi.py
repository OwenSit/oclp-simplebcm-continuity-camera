#!/usr/bin/env python3
"""Migrate a boot-tested SimpleBCM + FeatureUnlock USB OpenCore to the internal Mac EFI.

No formatting, blessing, root patching, NVRAM changes or USB writes.
Run with normal user Python after mounting both confirmed EFI partitions.
Defaults to PREVIEW; --apply is required to modify the target.
"""
import argparse
import datetime
import hashlib
import json
import os
import pathlib
import plistlib
import re
import shutil
import subprocess
import tempfile

BASE = pathlib.Path(__file__).resolve().parent.parent
VALIDATOR = None
UUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
BOOT_PATHS = ("System/Library/CoreServices/boot.efi", "EFI/BOOT/BOOTx64.efi")
LEGACY = {"IOSkywalkFamily.kext", "IO80211FamilyLegacy.kext",
          "IO80211FamilyLegacy.kext/Contents/PlugIns/AirPortBrcmNIC.kext"}

def require(ok, message):
    if not ok:
        raise SystemExit("STOP: " + message)

def diskinfo(identifier):
    return plistlib.loads(subprocess.check_output(
        ["/usr/sbin/diskutil", "info", "-plist", identifier]))

def verify_mount(identifier, internal):
    require(bool(re.fullmatch(r"disk\d+s1", identifier)), "Expected an EFI partition identifier ending in s1.")
    d = diskinfo(identifier)
    parent = d.get("ParentWholeDisk", "")
    require(d.get("DeviceIdentifier") == identifier and parent + "s1" == identifier
            and d.get("Content") == "EFI", "Not the expected EFI partition: " + identifier)
    whole = diskinfo(parent)
    require(whole.get("DeviceIdentifier") == parent
            and whole.get("WholeDisk", whole.get("Whole")) in (True, 1)
            and whole.get("Internal") == internal,
            "Physical disk location does not match the requested role: " + parent)
    require(whole.get("VirtualOrPhysical", "Physical") == "Physical", "Expected a physical disk.")
    if not internal:
        data = diskinfo(parent + "s2")
        require(data.get("ParentWholeDisk") == parent and data.get("VolumeName") == "SIMPLEBCM",
                "Source is not the known SimpleBCM USB.")
    mount = d.get("MountPoint")
    require(bool(mount), "Mount " + identifier + " first.")
    m = pathlib.Path(mount)
    require(m.parent == pathlib.Path("/Volumes") and not m.is_symlink() and os.path.ismount(m),
            "Unexpected EFI mount point: " + str(m))
    require((m / "EFI/OC/config.plist").is_file() and (m / "EFI/OC/OpenCore.efi").is_file(),
            "OpenCore does not exist on " + str(m))
    return m

def digest(p):
    h = hashlib.sha256()
    with p.open("rb") as f:
        for b in iter(lambda: f.read(1024 * 1024), b""):
            h.update(b)
    return h.hexdigest()

def tree_manifest(root):
    result = {}
    require(root.is_dir() and not root.is_symlink(), "Invalid tree: " + str(root))
    for p in sorted(root.rglob("*")):
        require(not p.is_symlink(), "Unexpected symbolic link: " + str(p))
        if p.is_file():
            result[p.relative_to(root).as_posix()] = [p.stat().st_size, digest(p)]
        elif not p.is_dir():
            require(False, "Unexpected special file: " + str(p))
    return result

def validate(oc):
    subprocess.run([str(VALIDATOR), str(oc / "config.plist")], check=True)

def check_working_config(oc, expected_hash):
    cfgpath = oc / "config.plist"
    require(digest(cfgpath) == expected_hash,
            "USB config does not exactly match the recorded successful Continuity Camera boot.")
    cfg = plistlib.loads(cfgpath.read_bytes())
    entries = {e["BundlePath"]: e for e in cfg["Kernel"]["Add"]}
    for name, version in (("SimpleBCM.kext", "1.2.1"), ("FeatureUnlock.kext", "1.1.7")):
        require(entries.get(name, {}).get("Enabled") is True, name + " is not enabled.")
        info = plistlib.loads((oc / "Kexts" / name / "Contents/Info.plist").read_bytes())
        require(info.get("CFBundleShortVersionString", info.get("CFBundleVersion")) == version,
                "Unexpected version for " + name)
    require(not any(entries.get(n, {}).get("Enabled") for n in LEGACY),
            "Legacy wireless entries are enabled.")
    require(not any(x.get("Enabled") and x.get("Identifier") == "com.apple.iokit.IOSkywalkFamily"
                    for x in cfg["Kernel"]["Block"]), "IOSkywalk block is enabled.")
    require("-disable_sidecar_mac" not in cfg["NVRAM"]["Add"][UUID]["boot-args"].split(),
            "FeatureUnlock Continuity Camera patch is disabled.")
    validate(oc)
    return cfg

def copy_verified(src, dst, expected):
    shutil.copytree(src, dst, copy_function=shutil.copyfile)
    require(tree_manifest(dst) == expected, "Copy verification failed: " + str(dst))

def replace_tree(target, source, expected, current, require_schema=True):
    # Stage the replacement beside OC on the same volume. No live files are
    # moved until the complete staged copy has been verified.
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    stage = target.parent / (".OC-stage-" + stamp)
    old = target.parent / (".OC-previous-" + stamp)
    require(not stage.exists() and not old.exists(), "Unexpected staging path collision.")
    needed = sum(x[0] for x in expected.values()) + 16 * 1024 * 1024
    require(shutil.disk_usage(target.parent).free >= needed,
            "Insufficient available space to stage another full OpenCore folder.")
    copy_verified(source, stage, expected)
    if require_schema:
        validate(stage)
    else:
        plistlib.loads((stage / "config.plist").read_bytes())
    require(tree_manifest(target) == current, "Target changed while staging. Original OC was not moved.")
    print("Staged and verified. Recovery folder on target:", old, flush=True)
    os.rename(target, old)
    try:
        os.rename(stage, target)
        require(tree_manifest(target) == expected, "Final copy verification failed.")
        if require_schema:
            validate(target)
        else:
            plistlib.loads((target / "config.plist").read_bytes())
        os.sync()
    except BaseException:
        # Keep any failed new files separate and put the original folder back.
        if target.exists():
            failed = target.parent / (".OC-failed-" + stamp)
            os.rename(target, failed)
        os.rename(old, target)
        os.sync()
        print("Previous internal OC restored after installation error.", flush=True)
        raise
    return old

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", help="external USB EFI partition; required except for restore")
    p.add_argument("--target", required=True, help="internal disk EFI partition")
    p.add_argument("--ocvalidate", type=pathlib.Path, required=True, help="validator matching both OpenCore executables")
    p.add_argument("--tested-config-sha256", help="SHA-256 of the USB config after actually boot-testing it; required except for restore")
    p.add_argument("--backup-dir", type=pathlib.Path, default=BASE / "local-backups", help="local non-public backup directory")
    g = p.add_mutually_exclusive_group()
    g.add_argument("--apply", action="store_true")
    g.add_argument("--restore", type=pathlib.Path, metavar="BACKUP_DIR")
    a = p.parse_args()
    global VALIDATOR
    VALIDATOR = a.ocvalidate.expanduser().resolve()
    require(VALIDATOR.is_file(), "Matching ocvalidate executable not found.")
    backup_root = a.backup_dir.expanduser().resolve()
    require(not str(backup_root).startswith("/Volumes/"), "Store backups on your data volume, not an EFI partition.")
    require(a.restore or (a.source and a.tested_config_sha256 and re.fullmatch(r"[0-9a-fA-F]{64}", a.tested_config_sha256)), "Provide --source and --tested-config-sha256 after boot testing your USB.")
    require(a.source != a.target, "USB and internal EFI must be different partitions.")
    dst = verify_mount(a.target, True)
    dst_oc = dst / "EFI/OC"
    print("Confirmed INTERNAL target:", a.target, dst, flush=True)
    if a.restore:
        backup = a.restore.expanduser().resolve()
        require(backup.parent == backup_root, "Unexpected backup directory.")
        metadata = json.loads((backup / "manifest.json").read_text())
        require(metadata["target_partition"] == a.target, "Backup is for a different target partition.")
        require(tree_manifest(dst_oc) == metadata["working_usb_OC"], "Current internal OC differs from the recorded installed copy. Stop for manual review.")
        old = backup / "original-OC"
        require(tree_manifest(old) == metadata["original_OC"], "Backup hash verification failed.")
        # Restore the exact verified original even if its pre-existing
        # redundant BlessOverride warning is rejected by ocvalidate.
        plistlib.loads((old / "config.plist").read_bytes())
        saved = replace_tree(dst_oc, old, metadata["original_OC"], metadata["working_usb_OC"], require_schema=False)
        print("Original internal OpenCore restored. Root patches unchanged.")
        print("Displaced working OpenCore kept at:", saved)
        return

    src = verify_mount(a.source, False)
    src_oc = src / "EFI/OC"
    require(src != dst, "Source and target mount points are identical.")
    print("Confirmed EXTERNAL source:", a.source, src, flush=True)
    cfg = check_working_config(src_oc, a.tested_config_sha256.lower())
    internal_cfg = plistlib.loads((dst_oc / "config.plist").read_bytes())
    require(cfg["PlatformInfo"] == internal_cfg["PlatformInfo"],
            "PlatformInfo differs between USB and internal EFI; stop for manual review.")
    require(digest(src_oc / "OpenCore.efi") == digest(dst_oc / "OpenCore.efi"),
            "Internal OpenCore executable differs from the USB; stop for manual review.")
    boot_found = False
    for rel in BOOT_PATHS:
        srcboot, dstboot = src / rel, dst / rel
        require(srcboot.is_file() == dstboot.is_file(),
                "Boot-entry layout differs: " + rel)
        if srcboot.is_file():
            require(digest(srcboot) == digest(dstboot),
                    "Bootloader file differs: " + rel)
            print("Existing internal boot entry is identical:", rel)
            boot_found = True
    require(boot_found, "No matching boot entry found.")
    src_manifest, dst_manifest = tree_manifest(src_oc), tree_manifest(dst_oc)
    if src_manifest == dst_manifest:
        print("Internal OpenCore already matches the working USB. No changes made.")
        return
    # The existing internal config may have a historical/redundant
    # BlessOverride validator warning, so validate the new copy, not the old.
    require(shutil.disk_usage(dst_oc.parent).free >= sum(x[0] for x in src_manifest.values()) + 16 * 1024 * 1024,
            "Insufficient space to stage the working copy on the internal EFI.")
    print("Confirmed: SimpleBCM 1.2.1 + FeatureUnlock 1.1.7, corrected boot arguments.")
    print("Only EFI/OC will be replaced; existing boot.efi and other bootloaders will be preserved.")
    if not a.apply:
        print("PREVIEW COMPLETE. No changes made.")
        return
    stamp = datetime.datetime.now().strftime("%Y%m%d-%H%M%S-%f")
    backup = backup_root / stamp
    backup.mkdir(parents=True, mode=0o700)
    copy_verified(dst_oc, backup / "original-OC", dst_manifest)
    original_boot = {}
    for rel in BOOT_PATHS:
        pth = dst / rel
        if pth.is_file():
            dest = backup / "original-boot" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(pth, dest)
            require(digest(dest) == digest(pth), "Boot file backup failed.")
            original_boot[rel] = digest(dest)
    (backup / "manifest.json").write_text(json.dumps({
        "target_partition": a.target, "source_partition": a.source,
        "original_OC": dst_manifest, "working_usb_OC": src_manifest,
        "original_boot": original_boot
    }, indent=2))
    print("Verified local backup:", backup, flush=True)
    print(f'Rollback: python3 "{pathlib.Path(__file__).resolve()}" --target {a.target} --ocvalidate "{VALIDATOR}" --backup-dir "{backup_root}" --restore "{backup}"', flush=True)
    displaced = replace_tree(dst_oc, src_oc, src_manifest, dst_manifest)
    print("SUCCESS: Internal OpenCore now matches the working USB.")
    print("Previous internal OC also retained on EFI at:", displaced)
    print("Root patches and the USB were not changed.")
    print("Keep USB available. Test internal EFI before removing the recovery folder.")

if __name__ == "__main__":
    main()
