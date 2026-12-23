#!/usr/bin/env python3
"""Compile test_audio_queue.c with the shim's sound queue under AddressSanitizer and run it. GPL-2.0-or-later."""
import subprocess
import sys
import tempfile
from pathlib import Path

TOOLS = Path(__file__).resolve().parent

with tempfile.TemporaryDirectory() as tmp:
    program = str(Path(tmp) / "audio-queue")
    subprocess.run(["cc", "-std=gnu11", "-g", "-fsanitize=address,undefined", "-fno-sanitize-recover=all", "-pthread",
                    "-I", str(TOOLS), str(TOOLS / "test_audio_queue.c"), "-o", program, "-lm"], check=True)
    sys.exit(subprocess.run([program], timeout=120).returncode)
