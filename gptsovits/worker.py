#!/usr/bin/env python3
"""Lean persistent GPT-SoVITS v2ProPlus TTS worker for Capri.

Communicates over stdin/stdout using newline-delimited JSON (same protocol as
omnivoice/worker.py and cosyvoice/worker.py). Tuned for 6 GB RTX 4050 GPUs:
runs full FP32 weights (~4.0-5.2 GB VRAM, TF32 + cuDNN benchmark) for maximum
anime/character voice accuracy without CPU offloading.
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
RUST_AUDIO_BIN = ROOT.parent / "bin" / ("capri-audio.exe" if os.name == "nt" else "capri-audio")
GSV_PKG = ROOT / "GPT_SoVITS"
for p in (str(ROOT), str(GSV_PKG), str(GSV_PKG / "eres2net")):
    if p not in sys.path:
        sys.path.insert(0, p)

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")

import numpy as np
import torch

AUDIO_EXTS = (".wav", ".ogg", ".mp3", ".flac", ".m4a")
PRETRAINED_DIR = GSV_PKG / "pretrained_models"


PROTO_OUT = sys.stdout
sys.stdout = sys.stderr


def log(msg: str) -> None:
    sys.stderr.write(f"[gptsovits] {msg}\n")
    sys.stderr.flush()


def send(obj: dict) -> None:
    PROTO_OUT.write(json.dumps(obj, ensure_ascii=False) + "\n")
    PROTO_OUT.flush()


def safe_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return stem or "voice"


def to_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    arr = np.asarray(audio)
    if arr.dtype == np.int16:
        f32 = arr.squeeze().astype(np.float32) / 32768.0
    else:
        f32 = np.asarray(arr, dtype=np.float32).squeeze()
        if f32.ndim > 1:
            f32 = f32.mean(axis=0) if f32.shape[0] <= 8 else f32.mean(axis=-1)
    if RUST_AUDIO_BIN.is_file():
        try:
            return subprocess.check_output(
                [str(RUST_AUDIO_BIN), str(int(sample_rate))],
                input=f32.astype("<f4").tobytes(),
            )
        except Exception:
            pass
    pcm = (np.clip(f32, -1.0, 1.0) * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def ensure_weights() -> dict:
    """Download only the minimal v2ProPlus inference weights from HuggingFace."""
    t2s = PRETRAINED_DIR / "s1v3.ckpt"
    vits = PRETRAINED_DIR / "v2Pro" / "s2Gv2ProPlus.pth"
    sv = PRETRAINED_DIR / "sv" / "pretrained_eres2netv2w24s4ep4.ckpt"
    hubert = PRETRAINED_DIR / "chinese-hubert-base"
    bert = PRETRAINED_DIR / "chinese-roberta-wwm-ext-large"

    if not (t2s.is_file() and vits.is_file() and sv.is_file() and (hubert / "config.json").is_file() and (bert / "config.json").is_file()):
        from huggingface_hub import snapshot_download

        log(f"Downloading GPT-SoVITS v2ProPlus inference weights to {PRETRAINED_DIR}...")
        PRETRAINED_DIR.mkdir(parents=True, exist_ok=True)
        snapshot_download(
            repo_id="lj1995/GPT-SoVITS",
            local_dir=str(PRETRAINED_DIR),
            allow_patterns=[
                "s1v3.ckpt",
                "v2Pro/s2Gv2ProPlus.pth",
                "sv/pretrained_eres2netv2w24s4ep4.ckpt",
                "chinese-hubert-base/*",
                "chinese-roberta-wwm-ext-large/*",
            ],
        )

    return {
        "t2s_weights_path": str(t2s),
        "vits_weights_path": str(vits),
        "cnhuhbert_base_path": str(hubert),
        "bert_base_path": str(bert),
    }


class Engine:
    def __init__(self, voices_dir: Path) -> None:
        self.voices_dir = voices_dir
        self.voices_dir.mkdir(parents=True, exist_ok=True)
        self.tts = None
        self.last_ref: str | None = None

    def ensure_model(self) -> None:
        if self.tts is not None:
            return
        os.chdir(str(ROOT))
        paths = ensure_weights()

        if torch.cuda.is_available():
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.benchmark = True
            free_gib = torch.cuda.mem_get_info(0)[0] / (1024 ** 3)
            # Full FP32 uses ~4.0-5.1 GB VRAM (target 4-6 GB high-quality sweet spot);
            # fall back to fp16 only if free VRAM is under 4.6 GB.
            use_half = os.environ.get("CAPRI_GPTSOVITS_FP16", "").lower() in ("1", "true") or free_gib < 4.6
            device = "cuda"
        else:
            use_half = False
            device = "cpu"

        from TTS_infer_pack.TTS import TTS, TTS_Config

        cfg_dict = {
            "custom": {
                "device": device,
                "is_half": use_half,
                "version": "v2ProPlus",
                **paths,
            }
        }
        log(f"Loading GPT-SoVITS v2ProPlus on {device} (is_half={use_half})...")
        tts_cfg = TTS_Config(cfg_dict)
        self.tts = TTS(tts_cfg)

        if torch.cuda.is_available():
            alloc = torch.cuda.memory_allocated() / (1024 ** 3)
            resv = torch.cuda.memory_reserved() / (1024 ** 3)
            log(f"Ready (VRAM alloc={alloc:.2f} GiB, reserved={resv:.2f} GiB).")
        else:
            log("Ready on CPU.")

    def find_audio_for(self, name: str) -> Path | None:
        direct = Path(name)
        if direct.is_file():
            return direct
        for ext in AUDIO_EXTS:
            cand = self.voices_dir / f"{name}{ext}"
            if cand.is_file():
                return cand
        return None

    def resolve_ref(self, voice_name: str, ref_audio: str | None = None, ref_text: str | None = None) -> tuple[Path, str]:
        stem = safe_stem(voice_name)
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
        return audio_path, transcript

    def synthesize(self, req: dict) -> dict:
        self.ensure_model()
        text = (req.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Empty text"}

        voice = (req.get("voice") or "").strip() or "Capri"
        speed = float(req.get("speed") or 1.0)
        ref_path, ref_text = self.resolve_ref(voice)

        inputs = {
            "text": text,
            "text_lang": (req.get("language") or "en").lower()[:2],
            "ref_audio_path": str(ref_path),
            "prompt_text": ref_text,
            "prompt_lang": (req.get("prompt_lang") or "en").lower()[:2],
            "top_k": int(req.get("top_k") or 15),
            "top_p": float(req.get("top_p") or 1.0),
            "temperature": float(req.get("temperature") or 1.0),
            "text_split_method": "cut0",
            "batch_size": 1,
            "speed_factor": speed,
            "streaming_mode": False,
            "parallel_infer": True,
        }

        sr = 32000
        chunks = []
        with torch.inference_mode():
            for out_sr, chunk in self.tts.run(inputs):
                sr = int(out_sr)
                chunks.append(chunk)

        if not chunks:
            return {"ok": False, "error": "GPT-SoVITS returned no audio"}
        audio = np.concatenate(chunks, axis=0)
        wav = to_wav_bytes(audio, sr)
        return {
            "ok": True,
            "wav_b64": base64.b64encode(wav).decode("ascii"),
            "sample_rate": sr,
        }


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
