# OCLP + SimpleBCM: Continuity Camera on a 2017 MacBook Air

An **unofficial, experimental** guide and tools for an Intel Mac whose Continuity Camera displays a black screen or repeatedly reconnects, or whose Bluetooth daemon consumes unusually high CPU on patched macOS Sequoia.

The approach keeps SimpleBCM in the EFI, uses the official FeatureUnlock patch, and applies only the OCLP root patches required by the tested Mac's graphics and built-in camera. It does **not** distribute a prebuilt EFI, Apple drivers, or third-party binaries.

## Tested configuration

| Component | Version / hardware |
| --- | --- |
| Mac | MacBook Air (13-inch, 2017), MacBookAir7,2 |
| CPU/GPU | Intel Broadwell / HD Graphics 6000 |
| Wi-Fi / Bluetooth | Broadcom BCM4360 / BCM20702 family |
| macOS | Sequoia 15.8.5, build 24H350 |
| OpenCore | 1.0.4 |
| OCLP | 2.5.1 (graphics/camera-only root patch launcher) |
| SimpleBCM | 1.2.1 RELEASE |
| FeatureUnlock | 1.1.7 RELEASE |

One real machine successfully booted from USB and subsequently from its internal EFI, with Wi-Fi, graphics acceleration and Continuity Camera working. This is **not** a general compatibility claim for other devices, newer builds, AirDrop, or long-term Bluetooth stability. The general-purpose adaptations of the scripts are new; see testing notes below.

## What was happening?

- `bluetoothd` occasionally consumed 150–170% CPU, with repeated vendor advertising command failures (status 1205). There were also wireless Continuity Camera reconnects.
- Moving from OCLP's Modern Wireless root patches to SimpleBCM restored Wi-Fi. The OCLP graphics root patches were installed separately.
- Continuity Camera was visible but black. Logs showed `Failed to init AVCMediaStreamNegotiatorSettings for mode=3`, with AVConference error 32033. The remote camera rule collection was nil; the system reported its HEVC capability as false.
- FeatureUnlock 1.1.7 was loaded, but the boot argument `-disable_sidecar_mac` kept its Continuity Camera patch from being selected. In that version, patch selection is nested inside the Sidecar-related conditional. Removing **only that argument** restored Continuity Camera on the tested machine. This can also enable Sidecar/AirPlay/Universal Control patches with their own compatibility risks. It does not magically add a hardware HEVC decoder.

Relevant upstream context: [FeatureUnlock 1.1.7 patch selection](https://github.com/acidanthera/FeatureUnlock/blob/1.1.7/FeatureUnlock/kern_start.cpp#L620-L668), [reconnect report #2448](https://github.com/acidanthera/bugtracker/issues/2448), [HEVC/black-screen report #2331](https://github.com/acidanthera/bugtracker/issues/2331).

## Before attempting anything

**Back up your data (Time Machine or equivalent) and your original EFI to a separate disk. Keep a known-good bootable USB and know how to use Option at startup.** These scripts are scoped to the versions above and may refuse to operate if your configuration is different. A passing ocvalidate result is not proof a Mac will boot.

Download the following from the original developers, not from unofficial mirrors:

- [OCLP 2.5.1](https://github.com/dortania/OpenCore-Legacy-Patcher/releases/tag/2.5.1): install its official app and obtain the matching source tree.
- [OpenCore 1.0.4](https://github.com/acidanthera/OpenCorePkg/releases/tag/1.0.4): use its matching `ocvalidate`.
- [SimpleBCM releases](https://github.com/laobamac/SimpleBCM/releases): extract the matching 1.2.1 RELEASE package for Sequoia.
- [FeatureUnlock 1.1.7](https://github.com/acidanthera/FeatureUnlock/releases/tag/1.1.7): extract RELEASE `FeatureUnlock.kext`.

Use your own original OCLP-generated EFI for this exact Mac. Never share the generated configuration, system serial numbers, UUIDs, MLB, ROM, logs with personal data, or backups.

## 1. Prepare a separate test EFI

Identify the internal disk with `diskutil list internal physical`. Mount only its EFI partition (e.g. `sudo diskutil mount disk0s1`, after confirming the identifier). Set the variables below to paths on **your** machine; the output parent must be on your data volume, not a mounted EFI.

```bash
ORIGINAL_EFI="/Volumes/EFI"
SIMPLEBCM="$HOME/Downloads/SimpleBCM-v1.2.1-RELEASE"
FEATUREUNLOCK="$HOME/Downloads/FeatureUnlock.kext"
OCVALIDATE="$HOME/Downloads/OpenCore-1/Utilities/ocvalidate/ocvalidate"

python3 scripts/prepare_efi.py \
  --source "$ORIGINAL_EFI" \
  --simplebcm "$SIMPLEBCM" \
  --featureunlock "$FEATUREUNLOCK" \
  --ocvalidate "$OCVALIDATE" \
  --output-parent "$HOME/Desktop"
```

This only creates a local copy. It disables the standalone IOSkywalkFamily and IO80211FamilyLegacy entries (including AirPortBrcmNIC), disables the IOSkywalkFamily Block/Exclude rule, inserts SimpleBCM, preserves AirportBrcmFixup as configured, enables FeatureUnlock, and removes `-disable_sidecar_mac`. It preserves the existing Apple-style `System/Library/CoreServices/boot.efi` and/or generic `EFI/BOOT/BOOTx64.efi`.

The initial stock EFI in the case study had a redundant Microsoft `Misc/BlessOverride` entry. If ocvalidate flags it, inspect the **copy** and correct only the redundant entry, then revalidate; do not ignore validation errors. The script stops on unexpected extra wireless patches, existing custom kext entries, or unexpected configuration. Do not wholesale substitute another person's EFI.

Prepare a **spare** USB drive using GUID Partition Map in Disk Utility, with a data volume named `SIMPLEBCM` (the migration helper uses that label as an additional guard). Formatting erases the selected USB, so verify its identity first. Mount the USB's EFI partition and copy the generated test folder's EFI and, if present, System folders to the root of that USB EFI partition. Preserve any `.VolumeIcon.icns` if desired. Do not target your internal EFI yet. Run ocvalidate against the USB's `EFI/OC/config.plist`.

## 2. Test Wi-Fi from USB before root patching

On the **original** OCLP boot, use OCLP's Post-Install Root Patch → Revert Root Patches to remove existing system-volume patches, including Modern Wireless. Reboot using the tested USB's OpenCore (hold Option at startup). Wi-Fi should work before graphics patching. Graphics acceleration may be absent temporarily.

If this fails, stop; use your recovery USB/original EFI and restore appropriate root patches rather than mixing two wireless stacks. Do not substitute an arbitrary SimpleBCM version, disable more security settings, or use a system-wide dylib injection shim.

```bash
sudo kmutil showloaded | grep -Ei 'SimpleBCM|FeatureUnlock'
sw_vers
```

## 3. Apply only the documented graphics/camera root patches

The launcher is deliberately locked to MacBookAir7,2, macOS build 24H350, and official OCLP 2.5.1 source/support payload. It checks five official Git blob hashes, requires the genuine installed OCLP app with its support image, verifies the precise four patch groups, and refuses to apply if the detected patch set is different, root patch metadata already exists, or SimpleBCM is not confirmed loaded.

Use Python 3.11 and the requirements from the official OCLP source, not a random package or an unverified fork. Example with Python 3.11 already installed:

```bash
OCLP_SOURCE="$HOME/Downloads/OpenCore-Legacy-Patcher-2.5.1"
python3.11 -m venv .venv
.venv/bin/python -m pip install -r "$OCLP_SOURCE/requirements.txt"

.venv/bin/python scripts/graphics_only_root_patcher.py --source "$OCLP_SOURCE" --preview
```

Expect exactly:

- Monterey GVA
- Monterey OpenCL
- Intel Broadwell
- PCIe FaceTime Camera
- Modern Wireless **excluded**

Only if the preview passes, the Mac is backed up and no macOS update is staged:

```bash
sudo .venv/bin/python scripts/graphics_only_root_patcher.py --source "$OCLP_SOURCE" --apply
```

Confirm the interactive prompt and keep the output. This uses the official root-patching implementation in an explicitly sudo-authorized local process, not a replacement for OCLP's signed privilege helper. It changes the system volume, not EFI, and requires a restart. Boot again through the same USB configuration. Do not accept a normal OCLP root patch prompt that reintroduces Modern Wireless.

## 4. Confirm Continuity Camera and monitor Bluetooth

Test the iPhone camera in QuickTime or FaceTime over Wi-Fi and USB, along with AirDrop, Handoff, built-in camera and graphics. The optional Python diagnostic requires PyObjC (available in the OCLP environment) and uses private frameworks read-only; run from an ordinary Terminal, not a sandbox.

```bash
.venv/bin/python scripts/diagnose_camera.py

sudo log show --last 3m --info --style compact \
  --predicate 'eventMessage CONTAINS[c] "AVCMediaStreamNegotiator" OR eventMessage CONTAINS[c] "VCPDec" OR eventMessage CONTAINS[c] "12906"' \
  | tail -80

top -l 5 -s 3 -o cpu -stats pid,command,cpu | grep -Ei 'bluetoothd|airportd|continuity'
```

The original troubleshooting also tested disabling Bluetooth LE multiple advertising (the `SupportsMultipleAdvertising` key under `LE` in `com.apple.MobileBluetooth.debug`, both the system and root-user preferences), which stopped the status-1205 error logs. That preference was **not** independently established as required for the final fix. It is intentionally not changed by these scripts. Avoid restarting Bluetooth during active connections; do not apply the optional preference blindly, as it can change Continuity behaviour. The black-screen failure persisted until FeatureUnlock's patch was enabled.

## 5. Optional: migrate the working USB EFI to the internal disk

Only after testing actual boots and features on USB. Keep the USB untouched as your recovery option. Identify disks afresh using diskutil; identifiers in examples are placeholders and may change.

```bash
diskutil list internal physical
diskutil list external physical
# Example only: confirm these identifiers first!
sudo diskutil mount disk0s1
sudo diskutil mount readOnly disk2s1
```

If the read-only mount fails and the correct partition is unmounted, a manual FAT mount may work:
`sudo mkdir -p /Volumes/SimpleBCM-EFI` and
`sudo mount -t msdos -o rdonly /dev/disk2s1 /Volumes/SimpleBCM-EFI`.
Do not format or repair an EFI to solve a mount failure.

Record the SHA-256 of the **boot-tested** config using your actual USB mount path:

```bash
USB_EFI="/Volumes/SimpleBCM-EFI"
TESTED_HASH="$(shasum -a 256 "$USB_EFI/EFI/OC/config.plist" | awk '{print $1}')"

python3 scripts/migrate_efi.py --source disk2s1 --target disk0s1 \
  --ocvalidate "$OCVALIDATE" --tested-config-sha256 "$TESTED_HASH"
```

This previews only. If all checks pass, add `--apply` to the same command. The script requires the internal/external roles to match, checks the two kext versions, hashes the working config, compares PlatformInfo privately, verifies the OpenCore executable and boot-entry files are identical, checks available space, backs up the original internal OC to `local-backups/`, stages and validates the replacement, and retains the displaced original OC on EFI. It changes only `EFI/OC` on the confirmed internal partition.

If it fails, stop and investigate rather than bypassing the checks. Save the printed rollback command and keep the backup **private**. The script's rollback restores the exact former EFI config if the installed copy still matches the manifest; root patches are separate. A rollback to original OCLP may require reapplying the original root patches.

Shut down, unplug USB, hold Option, select the internal EFI Boot, and verify the same kexts and features. If it does not boot, use the recovery USB.

## Future updates

EFI-injected kexts and config normally persist through a macOS update; system-volume root patches generally do not. Check upstream compatibility first, keep verified backups, disable automatic macOS downloads, and manually install compatible updates. Do not run stock OCLP Build and Install or apply all root patches over this custom setup.

The root-patch launcher is intentionally pinned to the exact model, build and source version. Do **not** simply change the build guard to force it onto a newer OS. Review new OCLP source, patch selection, package needs, SimpleBCM and FeatureUnlock compatibility and test on USB before migrating. Major upgrades are outside the scope.

See [Dortania update guide](https://dortania.github.io/OpenCore-Legacy-Patcher/UPDATE.html), [OCLP FAQ](https://dortania.github.io/OpenCore-Legacy-Patcher/FAQ), [SimpleBCM](https://github.com/laobamac/SimpleBCM), and [FeatureUnlock](https://github.com/acidanthera/FeatureUnlock).

## Credits and scope

Thanks to the maintainers and contributors of OpenCore, Lilu, FeatureUnlock, OpenCore Legacy Patcher and SimpleBCM, and to community members documenting Continuity Camera issues. This repository is independent of all upstream projects. It contains only independently authored helpers and documentation; upstream code and binaries are not bundled. The scripts are provided as-is, without warranty, and the published adaptations are not independently tested on additional hardware. Keep your own recovery plan.
