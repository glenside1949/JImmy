import os, sys, json, numpy as np, soundfile as sf
KD = os.environ.get("KOKORO_DIR", "kokoro")
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from scenes import VENDOR, STAFF, PROCESS, BILLING
from kokoro_onnx import Kokoro
k = Kokoro(os.path.join(KD, "kokoro.onnx"), os.path.join(KD, "voices.bin"))
ALL = {"vendor": VENDOR, "staff": STAFF, "process": PROCESS, "billing": BILLING}
for name in sys.argv[1:] or ALL:
    V = ALL[name]
    for i, s in enumerate(V["scenes"]):
        a, sr = k.create(s["vo"], voice="am_michael", speed=1.02, lang="en-us")
        sf.write(f"audio/{name}_{i:02d}.wav", a, sr)
        print(name, i, round(len(a)/sr, 1), flush=True)
