from __future__ import annotations

import math
import re
import subprocess
import wave
from array import array
from pathlib import Path

RATE = 48_000


def run(*args: str | Path, capture_stdout: bool = False) -> subprocess.CompletedProcess:
    cmd = ["ffmpeg", "-hide_banner", "-nostdin", "-y", *map(str, args)]
    proc = subprocess.run(cmd, stdout=subprocess.PIPE if capture_stdout else subprocess.DEVNULL, stderr=subprocess.PIPE)
    if proc.returncode:
        raise RuntimeError(f"ffmpeg failed: {' '.join(cmd)}\n{proc.stderr.decode(errors='replace')[-2000:]}")
    return proc


def write_wav(path: Path, samples: array, rate: int = RATE, channels: int = 1) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with wave.open(str(path), "wb") as out:
        out.setnchannels(channels)
        out.setsampwidth(2)
        out.setframerate(rate)
        out.writeframes(samples.tobytes())


def read_mono(path: Path, rate: int = RATE) -> array:
    proc = run("-i", path, "-ac", "1", "-ar", str(rate), "-f", "s16le", "-", capture_stdout=True)
    samples = array("h")
    samples.frombytes(proc.stdout)
    return samples


def wav_duration_s(path: Path) -> float:
    with wave.open(str(path), "rb") as src:
        return src.getnframes() / src.getframerate()


def db_to_gain(db: float) -> float:
    return 10 ** (db / 20)


def measure_loudness(path: Path) -> dict[str, float]:
    """Integrated loudness and true peak of the first audio stream, by EBU R128."""
    stderr = run("-i", path, "-map", "0:a:0", "-af", "ebur128=peak=true", "-f", "null", "-").stderr.decode()
    summary = stderr[stderr.rindex("Summary:"):]
    integrated = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1))
    peak = re.search(r"Peak:\s+(-?[\d.]+|-inf) dBFS", summary).group(1)
    return {"integrated_lufs": integrated, "true_peak_dbtp": -math.inf if peak == "-inf" else float(peak)}
