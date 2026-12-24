# Capri Desktop — Dual-OS Compatibility & Modular Rust Backend Plan

**Date:** 2026-12-23  
**Base Repository:** `capri-desktop` (`v1.0.4-13-g79570734`, PolyForm Noncommercial License 1.0.0)  
**Target Storage Root:** Portable external NVMe (`exfat`)  
- Linux (primary dev host: CachyOS, KDE Plasma on Wayland): `/run/media/zazw27/NVME-Z/Assistant/`  
- Windows (secondary verification target): `Z:\Assistant\`

> **Licensing & Attribution Reminder:** All work reusing Capri's code, sprites, animations, or assets remains under **PolyForm Noncommercial License 1.0.0** and preserves `LICENSE.md` (`Required Notice: Copyright 2026 Lachy (https://github.com/lachydotmcg)` and attribution to `https://github.com/lachydotmcg/capri-desktop`) plus `THIRD-PARTY-NOTICES.md`.

---

## 1. Strategic Direction: 1 UI + 1 Shared Data Root + 1 Modular Rust Backend

Instead of maintaining two separate desktop assistants (`app/` WinForms on Windows vs `cross/` Avalonia on Linux) with divergent personalities and memories:

1. **Keep Capri's UI, animations, sprites, and desktop interactivity** by standardizing on **`cross/` (Avalonia, `.NET 10`)** as the **single cross-platform UI ("Body")**:
   - Already supports Linux KDE Wayland window perching (`cross/KWin.cs`), Hyprland, niri, X11, macOS, and Windows (`WindowsDesk` in `cross/Desk.cs`).
   - Built once per OS (`linux-x64`, `win-x64`) from the exact same UI source tree.
2. **Unify Capri's identity into ONE shared portable `data/` directory** on the external NVMe (`Assistant/data/`):
   - Both Linux and Windows load the exact same `personality.md`, `me.md`, `memories.md`, `transcripts/`, `cross.json`, skins, and companion packs.
   - No hardcoded `/run/media/zazw27/NVME-Z/` or `Z:\` paths inside application code.
3. **Incrementally extract & optimize the backend into ONE modular Rust core (`capri-core`)** using **Functional Core, Imperative Shell (FCIS)**:
   - Pure functional domain logic (ADTs, exhaustive state transitions, typestate authorization tokens, memory ranking/compaction, prompt & leak sanitization).
   - Thin OS adapters (`capri-os-linux`, `capri-os-win`) for volume-UUID detection, symlink-canonical filesystem access, atomic writes, and portable encrypted secret storage (`exfat`-safe).

---

## 2. Target Portable Directory Layout

```text
Assistant/
├── bin/
│   ├── linux-x64/        # Compiled cross/ UI for Linux (+ future capri-core)
│   ├── win-x64/          # Compiled cross/ UI for Windows (+ future capri-core.exe)
│   ├── run-linux.sh      # Portable Linux launcher (sets CAPRI_DATA_DIR automatically)
│   └── run-windows.cmd   # Portable Windows launcher (sets CAPRI_DATA_DIR automatically)
├── data/                 # SINGLE shared Capri profile (Linux + Windows)
│   ├── personality.md
│   ├── me.md
│   ├── memories.md
│   ├── transcripts/
│   └── cross.json / cross-new.json
├── docs/
│   └── plans/            # Architecture and milestone plans
└── capri-desktop/        # Upstream repository + compatibility modifications
```

---

## 3. Milestone 1 — Dual-OS Portable Compatibility (Linux First, Windows Ready)

### Problems Solved
1. **Hardcoded OS-local data paths:** Upstream `cross/` hardcoded `Environment.GetFolderPath(SpecialFolder.ApplicationData)/Capri` (`~/.config/Capri` on Linux, `%APPDATA%\Capri` on Windows) across 7 files (`Pet.cs`, `LinuxProfile.cs`, `Program.cs`, `CompanionCli.cs`, `Eyes.cs`, `MainframeMods.cs`, `MainframeSheet.cs`).
2. **`exfat` POSIX mode crashes on Linux:** The portable NVMe is `exfat` (`fmask=0022,dmask=0022`), which does not support POSIX `chmod 0600`/`0700`. Upstream calls `File.SetUnixFileMode` and rejects non-private mode bits in `Speakers.cs`, `Pet.cs`, `CompanionBridge.cs`, `NativeAccount.cs`, `WebsiteDisk.cs`, `PlanBrain.cs`, and `LinuxProfile.cs`.
3. **`/run/media/` blocked by `FileKeeper.cs`:** Upstream `app/FileKeeper.cs` puts `/run` in `SystemFolders()` on `#if CROSS`, inadvertently blocking Linux external mounts under `/run/media/<user>/...`.

### Implementation Scope
- Add `cross/PortablePaths.cs`:
  - Resolves data root in priority order: `CAPRI_DATA_DIR` env var → `<BaseDir>/data` → `<BaseDir>/../../data` (`bin/<rid>/` layout) → OS default `ApplicationData/Capri`.
  - Detects non-POSIX portable filesystems on Linux via `/proc/self/mountinfo` (`exfat`, `vfat`, `fat`, `msdos`, `ntfs`, `ntfs3`, `fuseblk`) so strict `0600`/`0700` checks stay enforced on POSIX filesystems while portable `exfat` volumes work without crashing.
- Wire all 7 `SpecialFolder.ApplicationData` sites in `cross/` to `PortablePaths.DataFolder`.
- Route private-file mode operations in `cross/` through `PortablePaths` helpers.
- Update `app/FileKeeper.cs` (C# 5 compatible) to permit `/run/media/<user>/...` while continuing to block `/run` system directories, `$RECYCLE.BIN`, `System Volume Information`, and `.git`.
- Create `Assistant/data/` and portable launchers in `Assistant/bin/`.
- Build and test on Linux (KDE Wayland) once `.NET 10 SDK` is available; verify Windows (`win-x64`) next when booted into Windows.

---

## 4. Milestone 2 — Volume-UUID Detection & Safe Plug-In Notification

- Build a tiny, zero-bloat Rust watcher (`capri-watch`) per OS:
  - **Linux:** Detects the NVMe's filesystem UUID/serial via `udev` / sysfs / `/proc/self/mountinfo` and triggers a KDE desktop notification offering to launch Capri (never silently auto-executing tasks).
  - **Windows:** Watches `WM_DEVICECHANGE` / volume GUIDs and shows a toast/tray prompt to launch `bin\win-x64\Capri.exe`.
- Handles disconnection, remounting, and drive-letter/mount-path changes gracefully.

---

## 5. Milestone 3 — Modular Rust Backend (`capri-core`, Functional Core / Imperative Shell)

Gradually replace heavy/fragile backend components behind a clean local protocol while keeping Capri's Avalonia UI ("Body") unchanged:

1. **Read-Only Inspection & Canonical Path Engine:**
   - Real symlink canonicalization (`std::fs::canonicalize` + ancestor validation) fixing `FileKeeper` symlink bypasses.
   - Symmetric sensitive-path blocklists on Linux & Windows (`.ssh`, `.gnupg`, `.aws`, credential stores, `.env` redaction).
   - Fast bounded search across user roots and mounted portable volumes.
2. **Portable Encrypted Secret Vault (Solving `exfat` Plaintext Keys):**
   - Replaces Windows-only DPAPI and plaintext Linux `voice-key`/`brain-key` files with a portable Argon2id + XChaCha20-Poly1305 vault (with optional OS keyring caching per host).
3. **Typestate Per-Task Write Authorization:**
   - Pure policy engine (`ProposedOperation` → user-confirmed exact-path `AuthorizationToken` → single-use `AuthorizedExecution`).
   - Fixes `FileKeeper`'s unprompted `make_folder`/`undo`, casual chat-regex `"yes"` approval, and in-place non-atomic edits (upgrading to temp-file + `fsync` + atomic rename + verifiable undo ledger).
4. **Unified Memory, NetGate & MCP Skills Router:**
   - Markdown (`me.md`, `memories.md`, `transcripts/`) remains human-readable source of truth, accelerated by a local rebuildable FTS5 index.
   - Central Rust HTTP client enforcing `NetGate` privacy toggles across LLM providers and MCP servers.
   - Drops unsandboxed `.capri-code` in-process C# compilation in favor of MCP + `SKILL.md` (and optional WASM sandboxing later).

---

## 6. Build Notes on `exfat`

- **Rust builds:** Keep `CARGO_TARGET_DIR` on a native local filesystem (e.g., `/tmp/capri-target` on Linux, `%LOCALAPPDATA%\capri-target` on Windows) so Cargo avoids `exfat`'s 128 KiB cluster overhead and missing hardlinks/symlinks.
- **.NET builds:** Same principle—use local `BaseIntermediateOutputPath` or build into a local staging directory and copy finished self-contained output into `Assistant/bin/<rid>/`.
