"""test_pronunciation_evidence.py - Feature 6: the render script produces a paired
WAV (raw + normalised) for EVERY fixture, using the agent's real Rime config.
Rime is mocked (no key needed); the WAVs are real files written by the script."""
import importlib.util
import os
import sys
import wave

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
from test_support import check, FAILED  # noqa: E402

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
spec = importlib.util.spec_from_file_location("render_pron", os.path.join(ROOT, "evidence", "render_pronunciation.py"))
rp = importlib.util.module_from_spec(spec)
spec.loader.exec_module(rp)

CALLS = []


class FakeResp:
    status_code = 200
    content = (b"\x10\x00\xf0\xff" * 2205)          # 0.2 s of PCM @ 22050 Hz

    text = ""


def fake_post(url, headers=None, json=None, timeout=None):
    CALLS.append({"url": url, "headers": headers, "json": json})
    return FakeResp()


def test_pairs_for_every_fixture():
    import shutil
    shutil.rmtree(rp.OUT_DIR, ignore_errors=True)
    os.environ["RIME_API_KEY"] = "test-key"
    rc = rp.main([], post=fake_post)
    fx = rp.load_fixtures()
    check("script exits 0", rc == 0)
    check("at least 5 hard hospital fixtures", len(fx) >= 5, len(fx))
    for i in range(1, len(fx) + 1):
        a, b = (os.path.join(rp.OUT_DIR, f"{i:02d}_{k}.wav") for k in ("raw", "normalized"))
        ok = os.path.exists(a) and os.path.exists(b)
        if ok:
            with wave.open(a) as w:
                ok = (w.getframerate(), w.getnchannels(), w.getsampwidth()) == (22050, 1, 2)
        check(f"fixture {i:02d}: valid raw + normalised WAV pair (22050 Hz mono 16-bit)", ok)
    check("report written", os.path.exists(os.path.join(rp.OUT_DIR, "pronunciation_report.md")))


def test_uses_agents_rime_config_and_both_variants():
    first = CALLS[0]["json"]
    check("same coda/astra/pcm/22050 config as the agent",
          (first["modelId"], first["speaker"], first["audioFormat"], first["samplingRate"]) == ("coda", "astra", "pcm", 22050), first)
    check("no speed parameter is sent for evidence clips", "timeScaleFactor" not in first and "speedAlpha" not in first)
    texts = [c["json"]["text"] for c in CALLS]
    raw0 = rp.load_fixtures()[0]
    check("fixture 1 rendered BOTH raw and normalised text", raw0 in texts and rp.normalize_for_speech(raw0) in texts)
    check("normalised variant really differs from raw for the MRN fixture", rp.normalize_for_speech(raw0) != raw0)


def test_dry_run_needs_no_key_and_no_audio():
    os.environ.pop("RIME_API_KEY", None)
    n = len(CALLS)
    check("--dry-run works with no key", rp.main(["--dry-run"], post=fake_post) == 0)
    check("--dry-run makes no Rime calls", len(CALLS) == n)
    check("missing key without --dry-run -> exit 2 (clear error, no crash)", rp.main([], post=fake_post) == 2)


if __name__ == "__main__":
    print("=" * 50); print("test_pronunciation_evidence.py"); print("=" * 50)
    test_pairs_for_every_fixture()
    test_uses_agents_rime_config_and_both_variants()
    test_dry_run_needs_no_key_and_no_audio()
    print("\n" + ("FAILED: " + ", ".join(FAILED) if FAILED else "ALL test_pronunciation_evidence PASSED"))
    sys.exit(1 if FAILED else 0)
