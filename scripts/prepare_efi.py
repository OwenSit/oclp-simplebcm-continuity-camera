#!/usr/bin/env python3
"""Create a NEW local EFI test copy; never edit the source or install it.

For the documented Sequoia/OpenCore combination only. Obtain the kexts
and validator yourself from their original maintainers.
"""
import argparse
import copy
import pathlib
import plistlib
import shutil
import subprocess
import tempfile

LEGACY = {"IOSkywalkFamily.kext", "IO80211FamilyLegacy.kext",
          "IO80211FamilyLegacy.kext/Contents/PlugIns/AirPortBrcmNIC.kext"}
SKYWALK = "com.apple.iokit.IOSkywalkFamily"
UUID = "7C436110-AB2A-4BBB-A880-FE41995C9F82"
BOOT = ("System/Library/CoreServices", "EFI/BOOT")

def stop_if(condition, message):
    if condition:
        raise SystemExit("STOP: " + message)

def read(p):
    return plistlib.loads(p.read_bytes())

def check_kext(path, version, entry):
    stop_if(not path.is_dir(), "Kext directory not found: " + str(path))
    for key in ("ExecutablePath", "PlistPath"):
        rel = pathlib.Path(entry[key])
        stop_if(rel.is_absolute() or ".." in rel.parts or not (path / rel).is_file(), "Invalid " + key)
    info = read(path / entry["PlistPath"])
    stop_if(info.get("CFBundleShortVersionString", info.get("CFBundleVersion")) != version,
            "Unexpected kext version: " + str(path))

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source", required=True, type=pathlib.Path, help="Original EFI partition root, containing EFI/OC")
    p.add_argument("--simplebcm", required=True, type=pathlib.Path, help="Extracted SimpleBCM 1.2.1 RELEASE package")
    p.add_argument("--featureunlock", required=True, type=pathlib.Path, help="Extracted official FeatureUnlock 1.1.7 RELEASE .kext")
    p.add_argument("--ocvalidate", required=True, type=pathlib.Path, help="Matching OpenCore 1.0.4 ocvalidate")
    p.add_argument("--output-parent", required=True, type=pathlib.Path, help="Existing directory on the data volume")
    a = p.parse_args()
    src, package, fu, validator, parent = (x.expanduser().resolve() for x in
        (a.source, a.simplebcm, a.featureunlock, a.ocvalidate, a.output_parent))
    stop_if(not parent.is_dir() or parent == src or src in parent.parents or
            str(parent).startswith("/Volumes/"), "Use a separate output directory on the data volume.")
    oc = src / "EFI/OC"
    stop_if(not (oc / "OpenCore.efi").is_file() or not (oc / "config.plist").is_file(),
            "Expected an existing OCLP OpenCore EFI.")
    stop_if(not any((src / x).is_file() for x in (
        "System/Library/CoreServices/boot.efi", "EFI/BOOT/BOOTx64.efi")), "Original boot entry not found.")
    stop_if(not validator.is_file(), "Matching ocvalidate not found.")
    fragments = list(package.rglob("config.fragment.plist"))
    kexts = list(package.rglob("SimpleBCM.kext"))
    stop_if(len(fragments) != 1 or len(kexts) != 1, "Select only the extracted SimpleBCM RELEASE package.")
    frag = read(fragments[0])
    kernel = frag.get("Kernel", {})
    adds = kernel.get("Add", [])
    stop_if(len(adds) != 1 or adds[0].get("BundlePath") != "SimpleBCM.kext" or
            any(v for k,v in frag.items() if k != "Kernel") or
            any(v for k,v in kernel.items() if k != "Add"), "Unexpected SimpleBCM fragment; review manually.")
    simple = copy.deepcopy(adds[0])
    stop_if(set(simple) != {"Arch","BundlePath","Comment","Enabled","ExecutablePath","MaxKernel","MinKernel","PlistPath"}
            or simple["Arch"] not in ("x86_64","Any"), "Unexpected SimpleBCM schema.")
    simple["Enabled"] = True
    feature = {"Arch":"x86_64", "BundlePath":"FeatureUnlock.kext", "Comment":"FeatureUnlock", "Enabled":True,
               "ExecutablePath":"Contents/MacOS/FeatureUnlock", "MaxKernel":"", "MinKernel":"16.0.0",
               "PlistPath":"Contents/Info.plist"}
    check_kext(kexts[0], "1.2.1", simple)
    check_kext(fu, "1.1.7", feature)

    cfg = read(oc / "config.plist")
    stop_if(cfg["Misc"]["Security"]["Vault"] != "Optional", "Existing OpenCore vault is not Optional.")
    adds, blocks = cfg["Kernel"]["Add"], cfg["Kernel"]["Block"]
    byname = {x["BundlePath"]:x for x in adds}
    stop_if(len(byname) != len(adds), "Duplicate Kernel/Add entries.")
    stop_if(not all(byname.get(n, {}).get("Enabled") for n in LEGACY), "Expected active legacy wireless entries not found.")
    stop_if(not byname.get("Lilu.kext", {}).get("Enabled"), "Expected Lilu.")
    stop_if(any(x in byname or (oc/"Kexts"/x).exists() for x in ("SimpleBCM.kext","FeatureUnlock.kext")),
            "Existing custom kexts detected; review manually.")
    sky = [x for x in blocks if x.get("Identifier") == SKYWALK]
    stop_if(len(sky) != 1 or not sky[0].get("Enabled") or sky[0].get("Strategy") != "Exclude", "Expected stock IOSkywalk block not found.")
    stop_if(any(x.get("Enabled") and any(s in x.get("Identifier","").lower()
            for s in ("ioskywalk","io80211","airport.brcm","brcmnic")) for x in cfg["Kernel"].get("Patch",[])),
            "Extra active wireless patches require review.")
    for n in LEGACY:
        byname[n]["Enabled"] = False
    sky[0]["Enabled"] = False
    indexes = [i for i,x in enumerate(adds) if x.get("Enabled") and
               x["BundlePath"] in ("Lilu.kext","AirportBrcmFixup.kext")]
    adds.insert(max(indexes)+1,simple)
    adds.append(feature)
    nv = cfg["NVRAM"]["Add"][UUID]
    nv["boot-args"] = " ".join(x for x in nv["boot-args"].split() if x != "-disable_sidecar_mac")
    stop_if("boot-args" not in cfg["NVRAM"]["Delete"].get(UUID,[]),
            "Existing boot-args replacement policy differs; review manually.")

    dest = pathlib.Path(tempfile.mkdtemp(prefix="SimpleBCM-FeatureUnlock-",dir=parent))
    print("Local test folder:", dest, flush=True)
    shutil.copytree(oc,dest/"EFI/OC",symlinks=True)
    for rel in BOOT:
        if (src/rel).is_dir():
            (dest/rel).parent.mkdir(parents=True,exist_ok=True)
            shutil.copytree(src/rel,dest/rel,symlinks=True)
    if (src/".VolumeIcon.icns").is_file():
        shutil.copyfile(src/".VolumeIcon.icns",dest/".VolumeIcon.icns")
    for path,name in ((kexts[0],"SimpleBCM.kext"),(fu,"FeatureUnlock.kext")):
        shutil.copytree(path,dest/"EFI/OC/Kexts"/name,symlinks=True)
    cfgpath = dest/"EFI/OC/config.plist"
    cfgpath.write_bytes(plistlib.dumps(cfg,sort_keys=False))
    subprocess.run([str(validator),str(cfgpath)],check=True)
    print("Validated. Only a local test folder was created; source and disk unchanged.")
    print("Do not test alongside existing Modern Wireless root patches. Follow the README.")

if __name__ == "__main__":
    main()
