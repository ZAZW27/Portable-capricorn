//! Functional Rust audio DSP & WAV framing pipeline for Capri TTS.
//!
//! Pure functional transforms over immutable sample slices:
//!   f32le stdin -> trim_silence -> peak_normalize -> apply_fades -> s16le WAV stdout.
//! Zero external crates; compiles to a ~300 KB native binary.

use std::env;
use std::io::{self, Read, Write};

fn parse_f32le(bytes: &[u8]) -> Vec<f32> {
    bytes
        .chunks_exact(4)
        .map(|c| f32::from_le_bytes([c[0], c[1], c[2], c[3]]))
        .collect()
}

fn trim_silence(samples: &[f32], threshold: f32, pad: usize) -> &[f32] {
    let first = samples.iter().position(|&s| s.abs() >= threshold);
    let last = samples.iter().rposition(|&s| s.abs() >= threshold);
    match (first, last) {
        (Some(start), Some(end)) => {
            let s = start.saturating_sub(pad);
            let e = (end + 1 + pad).min(samples.len());
            &samples[s..e]
        }
        _ => samples,
    }
}

fn normalize_and_fade(samples: &[f32], target_peak: f32, fade_len: usize) -> Vec<i16> {
    let peak = samples
        .iter()
        .map(|s| s.abs())
        .fold(0.0_f32, f32::max);
    let gain = if peak > 1e-6 && peak > target_peak {
        target_peak / peak
    } else if peak > 1e-6 && peak < 0.5 {
        (target_peak / peak).min(2.0)
    } else {
        1.0
    };
    let n = samples.len();
    let f = fade_len.min(n / 4);

    samples
        .iter()
        .enumerate()
        .map(|(i, &s)| {
            let env = if f > 0 && i < f {
                i as f32 / f as f32
            } else if f > 0 && i >= n - f {
                (n - 1 - i) as f32 / f as f32
            } else {
                1.0
            };
            let v = (s * gain * env).clamp(-1.0, 1.0);
            (v * 32767.0) as i16
        })
        .collect()
}

fn encode_wav_mono_16(pcm: &[i16], sample_rate: u32) -> Vec<u8> {
    let data_bytes = (pcm.len() * 2) as u32;
    let byte_rate = sample_rate * 2;
    let mut out = Vec::with_capacity(44 + data_bytes as usize);
    out.extend_from_slice(b"RIFF");
    out.extend_from_slice(&(36 + data_bytes).to_le_bytes());
    out.extend_from_slice(b"WAVE");
    out.extend_from_slice(b"fmt ");
    out.extend_from_slice(&16u32.to_le_bytes());
    out.extend_from_slice(&1u16.to_le_bytes()); // PCM
    out.extend_from_slice(&1u16.to_le_bytes()); // mono
    out.extend_from_slice(&sample_rate.to_le_bytes());
    out.extend_from_slice(&byte_rate.to_le_bytes());
    out.extend_from_slice(&2u16.to_le_bytes()); // block align
    out.extend_from_slice(&16u16.to_le_bytes()); // bits per sample
    out.extend_from_slice(b"data");
    out.extend_from_slice(&data_bytes.to_le_bytes());
    for &s in pcm {
        out.extend_from_slice(&s.to_le_bytes());
    }
    out
}

fn main() -> io::Result<()> {
    let sample_rate: u32 = env::args()
        .nth(1)
        .and_then(|s| s.parse().ok())
        .unwrap_or(24000);

    let mut raw = Vec::new();
    io::stdin().read_to_end(&mut raw)?;

    let samples = parse_f32le(&raw);
    let trimmed = trim_silence(&samples, 0.008, (sample_rate / 25) as usize); // 40ms pad
    let pcm = normalize_and_fade(trimmed, 0.94, (sample_rate / 100) as usize); // 10ms fade
    let wav = encode_wav_mono_16(&pcm, sample_rate);

    let mut stdout = io::stdout().lock();
    stdout.write_all(&wav)?;
    stdout.flush()
}
