# Remaking the training videos

The videos at /training/team, /training/process and /training/vendors (see `jimmy/training.py`, `docs/training.md`) are made
from Jimmy's real pages with the fictional sample data (`jimmy/mockup.py`, `jimmy/dashboard_mock.py`).
Remake them when the pages change enough that the videos look out of date.

Needs: Python with `requirements.txt`, Node with Playwright and Chromium, ffmpeg, Inter fonts, and the
offline voice: `pip install kokoro-onnx soundfile` plus `kokoro-v1.0.int8.onnx` (saved as `kokoro.onnx`) and
`voices-v1.0.bin` (saved as `voices.bin`) from github.com/thewh1teagle/kokoro-onnx releases, in `$KOKORO_DIR`.

From an empty work folder (S = this folder, R = the repo root):

    python $S/mkmedia.py                                      # made-up photos and documents
    PYTHONPATH=$R JIMMY_FAKE=1 python $S/serve.py 8765 &      # sample Jimmy on 127.0.0.1 only (writes codes.json)
    node $S/capture.js && node $S/phones.js                   # phone-size screenshots -> shots/, meta.json
    node $S/capture_process.js                                # car process screens (after the two above)
    python $S/voice.py                                        # voiceover per scene -> audio/ (mkdir audio first)
    python $S/compose.py vendor staff process && python $S/vtt.py   # vendor.mp4, staff.mp4, process.mp4 + captions
    ffmpeg -ss 2 -i vendor.mp4 -frames:v 1 -vf scale=1280:-1 vendor.jpg   # posters (same for staff)

Copy them into `jimmy/static/training/` as `vendors.*`, `team.*` (staff -> team) and `process.*`. `compose.py` needs
the G49 logo as `logo.jpg` in the work folder (the sample server serves it at /jimmy.jpg).

The team video also uses one car process screen (`p_checkin_arb`), so run `capture_process.js` before composing it.

The words (on-screen captions and the voiceover) are in `scenes.py`. `serve.py` is a local test harness: it
turns off read-only and has a `/preview/run` hook that runs Python inside the sample, so never deploy it.
Never film real data: the pages must come from the sample.

Say VIN as one word: write `vin` in a scene's `vo` (the voice spells out `VIN` letter by letter); `vtt.py` writes
it back as VIN in the captions.
