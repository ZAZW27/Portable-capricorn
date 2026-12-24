# Portable-capricorn

> **Based on [lachydotmcg/capri-desktop](https://github.com/lachydotmcg/capri-desktop)** — extended into a portable, dual-OS (Linux & Windows) desktop AI companion with shared external storage, built-in local zero-shot TTS engines, a functional Rust audio DSP pipeline, and synced Neuro-sama-style segmented captions.

> [!IMPORTANT]
> **Unofficial Fan & Personal Extension Project**  
> This repository builds upon [Capri Desktop](https://github.com/lachydotmcg/capri-desktop) by `lachydotmcg` (inspired by `jpartnma_`). It is **not** affiliated with, approved, or endorsed by `lachydotmcg`, CD PROJEKT RED, HoYoverse / Cognosphere, any anime/game rights holders, or any voice actors.  
> **Personal API keys, chat history, memories, model weights, and third-party voice audio files are NOT included in this repository.**

---

## What's Added / Changed Over Upstream

- **Dual-OS Portable Storage (Linux + Windows):**
  - Shared `data/` directory on an external drive (e.g. `/nvme-z/Assistant/data` on Linux, `Z:\Assistant\data` on Windows) via `PortablePaths` so Capri keeps one unified memory, personality, chat log, and voice library across both OSes.
  - ExFAT-safe file handling (`FileKeeper`, credential/config storage) and portable build/launch scripts (`bin/build-linux.sh`, `bin/run-linux.sh`, `bin/build-windows.ps1`, `bin/run-windows.cmd`).
- **Three Built-In Local TTS Engines (No External HTTP Server Needed):**
  - **CosyVoice 3** (`Fun-CosyVoice3-0.5B-2512`, FP16 GPU + CPU ONNX tokenizer) with persistent zero-shot speaker caching (`cosyvoice3_spk2info.pt`).
  - **OmniVoice** (`k2-fsa/OmniVoice`) with `.pt` voice prompt snapshots and an optional standalone **OmniVoice Studio** Gradio UI for tuning/exporting custom voices.
  - **GPT-SoVITS** (`v2ProPlus`) worker integration.
  - Unified Mainframe engine picker, voice selector, one-click **`OFF`** shutdown (frees GPU VRAM immediately), and voice cloning support.
- **Functional Rust Audio DSP Pipeline (`capri-audio`):**
  - Pure functional audio post-processor compiled with LTO (`trim_silence → normalize_and_fade → encode_wav_mono_16`) shared across all local TTS workers.
- **Synced Segmented Captions & Seamless Intonation:**
  - Synthesizes each reply in a single continuous TTS pass for natural prosody while displaying Neuro-sama-style sentence-segmented speech bubbles timed to the audio.
- **Modular Voice Personalities & Fast Thinking Toggle:**
  - Per-voice `<VoiceName>.personality.md` toggle (`Persona: <Voice>` / `Persona: Capri`) in Mainframe.
  - One-click **`Think: OFF` / `Think: ON`** toggle in Mainframe for low-latency LLM replies, plus right-click quick chatbox access.

---

## Credits & Attribution

Huge thanks to the creators, maintainers, researchers, and artists whose work makes this project possible:

### Core Application
- **[Capri Desktop](https://github.com/lachydotmcg/capri-desktop)** by **[lachydotmcg](https://github.com/lachydotmcg)** — Original application, animations, sprites, Mainframe UI, cross-platform Avalonia port, and core companion features. Licensed under the [PolyForm Noncommercial License 1.0.0](capri-desktop/LICENSE.md).
- **Original concept inspiration:** `jpartnma_` (TikTok), as credited in upstream Capri Desktop.

### Local Text-to-Speech (TTS) Engines
- **[CosyVoice 3 (`FunAudioLLM/CosyVoice`)](https://github.com/FunAudioLLM/CosyVoice)** — Alibaba FunAudioLLM (`Fun-CosyVoice3-0.5B-2512`). Licensed under [Apache-2.0](https://github.com/FunAudioLLM/CosyVoice/blob/main/LICENSE).
- **[OmniVoice (`k2-fsa/OmniVoice`)](https://github.com/k2-fsa/OmniVoice)** — Next-gen Kaldi / k2-fsa. Licensed under [Apache-2.0](https://github.com/k2-fsa/OmniVoice/blob/master/LICENSE).
- **[GPT-SoVITS (`RVC-Boss/GPT-SoVITS`)](https://github.com/RVC-Boss/GPT-SoVITS)** — RVC-Boss (`v2ProPlus` pretrained weights). Licensed under [MIT](https://github.com/RVC-Boss/GPT-SoVITS/blob/main/LICENSE).

### Frameworks & Tooling
- **[Avalonia UI](https://github.com/AvaloniaUI/Avalonia)** & **[.NET](https://dotnet.microsoft.com/)** — Cross-platform desktop UI runtime.
- **[Rust](https://www.rust-lang.org/)** — Functional audio post-processing binary (`capri-audio`).
- **[FFmpeg](https://ffmpeg.org/)** — Audio decoding, resampling, and loudness normalization.
- **[PyTorch](https://pytorch.org/)** & **[ONNX Runtime](https://onnxruntime.ai/)** — Local neural TTS inference.

### Voice Packs & Character References (User-Supplied / Not Bundled)
This setup supports custom user-supplied zero-shot voice references stored locally in `data/voices/` (excluded from version control). Credits for the character voices and personas tested in this configuration:

| Local Voice Profile | Character / Source | Rights Holder | Voice Actor (EN) | Audio Reference Source |
| :--- | :--- | :--- | :--- | :--- |
| `Capri` | **Silver Wolf** (*Honkai: Star Rail*) | HoYoverse / Cognosphere | Melissa Fahn | [Honkai: Star Rail Wiki](https://honkai-star-rail.fandom.com/wiki/Silver_Wolf/Voice-Overs) |
| `HuTao` | **Hu Tao** (*Genshin Impact*) | HoYoverse / Cognosphere | Brianna Knickerbocker | [Genshin Impact Wiki](https://genshin-impact.fandom.com/wiki/Hu_Tao/Voice-Overs) |
| `Furina` | **Furina** (*Genshin Impact*) | HoYoverse / Cognosphere | Amber Lee Connors | [Genshin Impact Wiki](https://genshin-impact.fandom.com/wiki/Furina/Voice-Overs) |
| `capri-v2` | Custom AI-generated reference | User-provided | N/A (synthetic) | Generated via [Fish Audio](https://fish.audio/) |

> All game characters, voice lines, and trademarks belong to their respective owners and voice actors. Voice samples are used strictly for personal, non-commercial local experimentation and are not redistributed in this repository.

---

## License

- All modifications to `capri-desktop` remain under the original **[PolyForm Noncommercial License 1.0.0](capri-desktop/LICENSE.md)** (non-commercial use only).
- Third-party TTS engines (`CosyVoice`, `OmniVoice`, `GPT-SoVITS`) retain their respective upstream licenses listed above.
