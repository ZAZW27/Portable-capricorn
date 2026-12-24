# Patches

This directory contains our per-file modifications and new source files layered on top of upstream repositories, keeping upstream git history untouched:

- `capri-desktop/new/` — Brand-new C# files added to `capri-desktop/`:
  - `cross/PortablePaths.cs` — Unified dual-OS external drive path resolution
  - `cross/OmniVoiceSpeaker.cs` — Local stdio JSON-RPC client for CosyVoice 3, OmniVoice, and GPT-SoVITS
- `capri-desktop/diffs/` — Per-file unified diffs against [lachydotmcg/capri-desktop](https://github.com/lachydotmcg/capri-desktop)
- `omnivoice-studio/demo.py.patch` — Adds direct `.pt` + `.json` voice snapshot export to [k2-fsa/OmniVoice](https://github.com/k2-fsa/OmniVoice)

## Applying Patches

```bash
# Inside a fresh clone of lachydotmcg/capri-desktop:
cp -r ../patches/capri-desktop/new/* .
for p in ../patches/capri-desktop/diffs/*.patch; do
  git apply "$p"
done
```
