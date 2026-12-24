#!/usr/bin/env python3
"""Lean persistent OmniVoice TTS worker for Capri.

Communicates over stdin/stdout using newline-delimited JSON.
No web GUI, no HTTP server. Starts lazily when voice is enabled and exits
immediately when stdin closes or 'shutdown' is received.

Voice snapshots (.pt) are stored in the shared portable voices directory
(e.g. Assistant/data/voices/) so both Linux and Windows reuse pre-encoded
VoiceClonePrompt tensors without re-running reference encoding or ASR.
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
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

os.environ.setdefault("PYTORCH_CUDA_ALLOC_CONF", "expandable_segments:True")
os.environ.setdefault("TRITON_DEFAULT_FP_FUSION", "1")

import numpy as np
import torch
from omnivoice import OmniVoice, VoiceClonePrompt
from omnivoice.models.omnivoice import OmniVoiceGenerationConfig

DEFAULT_MODEL = os.environ.get("CAPRI_OMNIVOICE_MODEL", "k2-fsa/OmniVoice")
DEFAULT_INSTRUCT = os.environ.get(
    "CAPRI_OMNIVOICE_INSTRUCT",
    "female, young adult, energetic, playful, clear voice",
)
AUDIO_EXTS = (".wav", ".mp3", ".flac", ".ogg", ".m4a")


def log(msg: str) -> None:
    sys.stderr.write(f"[omnivoice] {msg}\n")
    sys.stderr.flush()


def send(obj: dict) -> None:
    sys.stdout.write(json.dumps(obj, ensure_ascii=False) + "\n")
    sys.stdout.flush()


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
        except Exception:
            pass
    arr = np.clip(arr, -1.0, 1.0)
    pcm = (arr * 32767.0).astype("<i2")
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(int(sample_rate))
        wf.writeframes(pcm.tobytes())
    return buf.getvalue()


def safe_stem(name: str) -> str:
    stem = re.sub(r"[^A-Za-z0-9._-]+", "_", name.strip()).strip("._-")
    return stem or "voice"


class Engine:
    def __init__(self, voices_dir: Path) -> None:
        self.voices_dir = voices_dir
        self.voices_dir.mkdir(parents=True, exist_ok=True)
        self.model = None
        self.prompt_cache: dict[str, VoiceClonePrompt] = {}
        self.asr_loaded = False

    def load_voice_config(self, voice_name: str) -> dict:
        stem = safe_stem(voice_name)
        cfg_path = self.voices_dir / f"{stem}.json"
        if cfg_path.is_file():
            try:
                data = json.loads(cfg_path.read_text(encoding="utf-8"))
                if isinstance(data, dict):
                    return data
            except Exception as exc:
                log(f"Ignoring invalid voice config {cfg_path.name}: {exc}")
        return {}

    def ensure_model(self) -> None:
        if self.model is not None:
            return
        use_cuda = torch.cuda.is_available()
        device = "cuda:0" if use_cuda else "cpu"
        dtype = torch.float16 if use_cuda else torch.float32
        if use_cuda:
            torch.backends.cuda.matmul.allow_tf32 = True
            torch.backends.cudnn.benchmark = True
        log(f"Loading {DEFAULT_MODEL} on {device} ({dtype})...")
        self.model = OmniVoice.from_pretrained(
            DEFAULT_MODEL,
            device_map=device,
            dtype=dtype,
            use_kernels=False,
        )
        if use_cuda and os.environ.get("CAPRI_OMNIVOICE_COMPILE", "1") != "0":
            try:
                log("Compiling OmniVoice backbone with torch.compile(dynamic=True)...")
                self.model.llm = torch.compile(self.model.llm, dynamic=True)
            except Exception as exc:
                log(f"torch.compile unavailable, using eager mode: {exc}")
        log(f"Ready (sample_rate={self.model.sampling_rate}).")

    def find_audio_for(self, name: str) -> Path | None:
        direct = Path(name)
        if direct.is_file():
            return direct
        for ext in AUDIO_EXTS:
            cand = self.voices_dir / f"{name}{ext}"
            if cand.is_file():
                return cand
        return None

    def get_or_create_snapshot(
        self,
        voice_name: str,
        ref_audio: str | None = None,
        ref_text: str | None = None,
    ) -> VoiceClonePrompt:
        stem = safe_stem(voice_name)
        pt_path = self.voices_dir / f"{stem}.pt"

        if stem in self.prompt_cache and ref_audio is None:
            return self.prompt_cache[stem]

        if pt_path.is_file() and ref_audio is None:
            log(f"Loading cached snapshot {pt_path.name}")
            prompt = VoiceClonePrompt.load(str(pt_path), map_location="cpu")
            self.prompt_cache[stem] = prompt
            return prompt

        audio_path = Path(ref_audio) if ref_audio else self.find_audio_for(stem)
        if audio_path is None or not audio_path.is_file():
            raise FileNotFoundError(f"Voice '{voice_name}' not found in {self.voices_dir}")

        self.ensure_model()

        transcript = (ref_text or "").strip() or None
        if transcript is None:
            txt_sidecar = audio_path.with_suffix(".txt")
            if txt_sidecar.is_file():
                transcript = txt_sidecar.read_text(encoding="utf-8", errors="ignore").strip() or None

        if transcript is None and not self.asr_loaded:
            if hasattr(self.model, "load_asr_model"):
                log("No transcript sidecar found; loading ASR once to transcribe reference clip...")
                self.model.load_asr_model()
                self.asr_loaded = True

        log(f"Encoding voice snapshot '{stem}' from {audio_path.name}...")
        with torch.inference_mode():
            prompt = self.model.create_voice_clone_prompt(
                ref_audio=str(audio_path),
                ref_text=transcript,
            )
        if torch.cuda.is_available():
            torch.cuda.empty_cache()
        tmp_path = pt_path.with_suffix(".pt.tmp")
        prompt.save(str(tmp_path))
        tmp_path.replace(pt_path)
        self.prompt_cache[stem] = prompt
        log(f"Saved shared voice snapshot: {pt_path.name}")
        return prompt

    def synthesize(self, req: dict) -> dict:
        self.ensure_model()
        text = (req.get("text") or "").strip()
        if not text:
            return {"ok": False, "error": "Empty text"}

        voice = (req.get("voice") or "").strip()
        vcfg = self.load_voice_config(voice) if (voice and voice != "default") else {}
        language = (req.get("language") or vcfg.get("language") or "").strip() or None
        speed = req.get("speed") if req.get("speed") is not None else vcfg.get("speed")
        num_step = int(vcfg.get("num_step") or req.get("num_step") or 32)
        guidance_scale = float(vcfg.get("guidance_scale") if vcfg.get("guidance_scale") is not None else (req.get("guidance_scale") or 2.0))
        t_shift = float(vcfg.get("t_shift") if vcfg.get("t_shift") is not None else 0.1)
        denoise = bool(vcfg.get("denoise", True))
        preprocess_prompt = bool(vcfg.get("preprocess_prompt", True))
        postprocess_output = bool(vcfg.get("postprocess_output", True))

        gen_config = OmniVoiceGenerationConfig(
            num_step=num_step,
            guidance_scale=guidance_scale,
            t_shift=t_shift,
            denoise=denoise,
            preprocess_prompt=preprocess_prompt,
            postprocess_output=postprocess_output,
        )
        kwargs: dict = {"text": text, "generation_config": gen_config}
        if language:
            kwargs["language"] = language
        if speed is not None:
            kwargs["speed"] = float(speed)

        if voice and voice != "default":
            prompt = self.get_or_create_snapshot(voice)
            kwargs["voice_clone_prompt"] = prompt
        else:
            kwargs["instruct"] = (req.get("instruct") or "").strip() or DEFAULT_INSTRUCT

        with torch.inference_mode():
            audios = self.model.generate(**kwargs)

        wav = to_wav_bytes(audios[0], self.model.sampling_rate)
        return {
            "ok": True,
            "wav_b64": base64.b64encode(wav).decode("ascii"),
            "sample_rate": int(self.model.sampling_rate),
        }

    def snapshot(self, req: dict) -> dict:
        audio = (req.get("audio") or "").strip()
        if not audio:
            return {"ok": False, "error": "Missing audio path"}
        name = (req.get("name") or "").strip() or Path(audio).stem
        ref_text = (req.get("ref_text") or "").strip() or None
        self.get_or_create_snapshot(name, ref_audio=audio, ref_text=ref_text)
        return {"ok": True, "voice": safe_stem(name)}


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
