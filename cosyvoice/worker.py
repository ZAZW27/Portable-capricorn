#!/usr/bin/env python3
"""Lean persistent CosyVoice 2 TTS worker for Capri.

Communicates over stdin/stdout using newline-delimited JSON (same protocol as
omnivoice/worker.py). Tuned for 6 GB RTX 4050 GPUs: runs full FP32 weights
(~4.0-4.8 GB VRAM, TF32 + cuDNN benchmark) for maximum fidelity without
CPU offloading, and caches zero-shot speaker prompts in Assistant/data/voices/.
"""

import base64
import io
import json
import os
import re
import subprocess
import sys
import wave
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MATCHA = ROOT / "third_party" / "Matcha-TTS"
for p in (str(ROOT), str(MATCHA)):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

import numpy as np
import soundfile as sf
import torch
import torchaudio

AUDIO_EXTS = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
RUST_AUDIO_BIN = ROOT.parent / "bin" / ("capri-audio.exe" if os.name == "nt" else "capri-audio")
DEFAULT_MODEL_DIR = Path(
    os.environ.get(
        "CAPRI_COSYVOICE_MODEL_DIR",
        str(ROOT.parent / "models" / "Fun-CosyVoice3-0.5B-2512"),
    )
)


PROTO_OUT = sys.stdout
sys.stdout = sys.stderr


def log(msg: str) -> None:
    sys.stderr.write(f"[cosyvoice] {msg}\n")
    sys.stderr.flush()


def send(obj: dict) -> None:
    PROTO_OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    PROTO_OUT.flush()


def safe_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return stem or "voice"


def to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    arr = np.asarray(audio, dtype=np.float32).squeeze()
    if arr.ndim > 1:
        arr = arr.mean(axis=0) if arr.shape[0] <= 8 else arr.mean(axis=-1)
    if RUST_AUDIO_BIN.is_file():
        try:
            return subprocess.check_output(
                [str(RUST_AUDIO_BIN), str(int(sample_rate))],
                input=arr.astype("<f4").tobytes(),
            )
        except Exception as exc:
            log(f"capri-audio fallback to Python WAV: {exc}")
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def load_prompt_16k(path: Path) -> torch.Tensor:
    wav, sr = sf.read(str(path), dtype="float32")
    if wav.ndim > 1:
        wav = wav.mean(axis=-1)
    t = torch.from_numpy(wav).unsqueeze(0)
    if sr != 16000:
        t = torchaudio.functional.resample(t, sr, 16000)
    return t


class Engine:
    def __init__(self, voices_dir: Path) -> None:
        self.voices_dir = voices_dir
        self.voices_dir.mkdir(parents=True, exist_ok=True)
        self.model = None
        self.cached_spks: set[str] = set()

    def ensure_model(self) -> None:
        if self.model is not None:
            return
        if not (DEFAULT_MODEL_DIR / "cosyvoice3.yaml").is_file() and not (DEFAULT_MODEL_DIR / "cosyvoice2.yaml").is_file():
            from huggingface_hub import snapshot_download

            log(f"Downloading FunAudioLLM/Fun-CosyVoice3-0.5B-2512 to {DEFAULT_MODEL_DIR}...")
            DEFAULT_MODEL_DIR.mkdir(parents=True, exist_ok=True)
            snapshot_download(
                repo_id="FunAudioLLM/Fun-CosyVoice3-0.5B-2512",
                local_dir=str(DEFAULT_MODEL_DIR),
                ignore_patterns=["*trt*", "vllm/*", "*batch.onnx", "flow.decoder.estimator*", "llm.rl.pt", "asset/*"],
            )

        if torch.cuda.is_available():
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.benchmark = True
            use_fp16 = os.environ.get("CAPRI_COSYVOICE_FP16", "1").lower() not in ("0", "false")
        else:
            use_fp16 = False

        from cosyvoice.cli.cosyvoice import AutoModel

        self.is_v3 = (DEFAULT_MODEL_DIR / "cosyvoice3.yaml").is_file()
        log(f"Loading {'CosyVoice3' if self.is_v3 else 'CosyVoice2'} (fp16={use_fp16})...")
        self.model = AutoModel(
            model_dir=str(DEFAULT_MODEL_DIR),
            load_trt=False,
            fp16=use_fp16,
        )
        # Load any previously persisted zero-shot speakers (separate file for v3 vs v2)
        spk_name = "cosyvoice3_spk2info.pt" if self.is_v3 else "cosyvoice_spk2info.pt"
        spk_file = self.voices_dir / spk_name
        if spk_file.is_file():
            try:
                saved = torch.load(str(spk_file), map_location="cpu")
                if isinstance(saved, dict):
                    self.model.frontend.spk2info.update(saved)
                    self.cached_spks.update(saved.keys())
            except Exception as exc:
                log(f"Could not load {spk_file.name}: {exc}")

        if torch.cuda.is_available():
            alloc = torch.cuda.memory_allocated() / (1024 ** 3)
            resv = torch.cuda.memory_reserved() / (1024 ** 3)
            log(f"Ready (sample_rate={self.model.sample_rate}, VRAM alloc={alloc:.2f} GiB, reserved={resv:.2f} GiB).")
        else:
            log(f"Ready on CPU (sample_rate={self.model.sample_rate}).")

    def find_audio_for(self, name: str) -> Path | None:
        direct = Path(name)
        if direct.is_file():
            return direct
        for ext in AUDIO_EXTS:
            cand = self.voices_dir / f"{name}{ext}"
            if cand.is_file():
                return cand
        return None

    def ensure_speaker(self, voice_name: str, ref_audio: str | None = None, ref_text: str | None = None) -> str:
        self.ensure_model()
        stem = safe_stem(voice_name)
        if stem in self.cached_spks and ref_audio is None:
            return stem

        audio_path = Path(ref_audio) if ref_audio else self.find_audio_for(stem)
        if audio_path is None or not audio_path.is_file():
            raise FileNotFoundError(f"Voice '{voice_name}' audio not found in {self.voices_dir}")

        transcript = (ref_text or "").strip()
        if not transcript:
            txt_sidecar = audio_path.with_suffix(".txt")
            if txt_sidecar.is_file():
                transcript = txt_sidecar.read_text(encoding="utf-8", errors="ignore").strip()
        if not transcript:
            raise ValueError(f"Missing reference transcript (.txt) for voice '{stem}'")

        if getattr(self, "is_v3", False) and "<|endofprompt|>" not in transcript:
            transcript = "You are a helpful assistant.<|endofprompt|>" + transcript

        log(f"Caching {'CosyVoice3' if getattr(self, 'is_v3', False) else 'CosyVoice2'} speaker '{stem}' from {audio_path.name}...")
        with torch.inference_mode():
            self.model.add_zero_shot_spk(transcript, str(audio_path), stem)
        self.cached_spks.add(stem)

        spk_name = "cosyvoice3_spk2info.pt" if getattr(self, "is_v3", False) else "cosyvoice_spk2info.pt"
        spk_file = self.voices_dir / spk_name
        tmp = spk_file.with_suffix(".pt.tmp")
        torch.save(self.model.frontend.spk2info, str(tmp))
        tmp.replace(spk_file)
        return stem

    def synthesize(self, req: dict) -> dict:
        self.ensure_model()
        text = (req.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Empty text"}
        voice = (req.get("voice") or "").strip() or "Capri"
        speed = float(req.get("speed") or 1.0)
        spk_id = self.ensure_speaker(voice)

        chunks = []
        with torch.inference_mode():
            for out in self.model.inference_zero_shot(
                text, "", None, zero_shot_spk_id=spk_id, stream=False, speed=speed
            ):
                chunks.append(out["tts_speech"].cpu().numpy())

        if not chunks:
            return {"ok": False, "error": "CosyVoice2 returned no audio"}
        audio = np.concatenate(chunks, axis=-1)
        wav = to_wav_bytes(audio, self.model.sample_rate)
        return {
            "ok": True,
            "wav_b64": base64.b64encode(wav).decode("ascii"),
            "sample_rate": int(self.model.sample_rate),
        }

    def synthesize_stream(self, req: dict, req_id: int) -> None:
        self.ensure_model()
        text = (req.get("text") or "").strip()
        if not text:
            send({"id": req_id, "ok": False, "error": "Empty text"})
            return
        voice = (req.get("voice") or "").strip() or "Capri"
        speed = float(req.get("speed") or 1.0)
        spk_id = self.ensure_speaker(voice)

        got_any = False
        with torch.inference_mode():
            for out in self.model.inference_zero_shot(
                text, "", None, zero_shot_spk_id=spk_id, stream=True, speed=speed
            ):
                chunk = out["tts_speech"].cpu().numpy()
                if chunk.size == 0:
                    continue
                wav = to_wav_bytes(chunk, self.model.sample_rate)
                got_any = True
                send({
                    "id": req_id,
                    "ok": True,
                    "chunk": True,
                    "wav_b64": base64.b64encode(wav).decode("ascii"),
                    "sample_rate": int(self.model.sample_rate),
                })

        if not got_any:
            send({"id": req_id, "ok": False, "error": "CosyVoice3 returned no audio"})
        else:
            send({"id": req_id, "ok": True, "done": True})

    def snapshot(self, req: dict) -> dict:
        audio = (req.get("audio") or "").strip()
        if not audio:
            return {"ok": False, "error": "Missing audio path"}
        name = (req.get("name") or "").strip() or Path(audio).stem
        ref_text = (req.get("ref_text") or "").strip() or None
        stem = self.ensure_speaker(name, ref_audio=audio, ref_text=ref_text)
        return {"ok": True, "voice": stem}


def main() -> int:
    voices_dir = Path(sys.argv[1]) if len(sys.argv) > 1 else (ROOT.parent / "data" / "voices")
    engine = Engine(voices_dir)

    for raw in sys.stdin:
        line = raw.strip()
        if not line:
            continue
        req_id = 0
        try:
            req = json.loads(line)
            req_id = int(req.get("id", 0))
            op = req.get("op", "")
            if op == "shutdown":
                send({"id": req_id, "ok": True})
                return 0
            if op == "warm":
                engine.ensure_model()
                send({"id": req_id, "ok": True})
            elif op == "snapshot":
                res = engine.snapshot(req)
                res["id"] = req_id
                send(res)
            elif op == "synthesize_stream":
                engine.synthesize_stream(req, req_id)
            elif op == "synthesize":
                res = engine.synthesize(req)
                res["id"] = req_id
                send(res)
            else:
                send({"id": req_id, "ok": False, "error": f"Unknown op: {op}"})
        except Exception as exc:
            log(f"Error: {exc}")
            send({"id": req_id, "ok": False, "error": str(exc)})
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
