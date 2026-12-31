"""The real Player and Receiver over a virtual cable, decoded by jt9. No radio or sound interface."""
import pathlib, subprocess, sys, time
sys.path.insert(0, str(pathlib.Path(__file__).parent.parent))
from ham891 import audio, ft8
c = subprocess.Popen(["pw-loopback", "--channels=1", "--capture-props=media.class=Audio/Sink node.name=ham_t_in priority.session=1",
                      "--playback-props=media.class=Audio/Source node.name=ham_t_out priority.session=1"]); time.sleep(1.5)
rx = audio.Receiver(["arecord", "-q", "-D", "pipewire:NODE=ham_t_out", "-f", "S16_LE", "-r", "12000", "-c", "1", "-t", "raw"])
pl = audio.Player(["aplay", "-q", "-D", "pipewire:NODE=ham_t_in", "-f", "S16_LE", "-r", "48000", "-c", "1", "-t", "raw"])
try:
    rx.start(); time.sleep(16.2 - time.time() % 15 if time.time() % 15 > 1 else 0.2); slot = time.time() // 15 * 15
    late = time.time() - slot - 0.5; y = ft8.waveform(ft8.tones("CQ KD7XAB DN36"), 1500, level_db=-8)
    pl.start(y[int(max(0, late) * 48000):])
    while pl.playing(): time.sleep(0.05)
    end = time.time() - slot; time.sleep(max(0, slot + 13.8 - time.time())); d = ft8.decode(rx.since(slot), "KD7XAB")
    print("started %.2fs late, ended %.2fs into slot, level %.0f dB, spectrum bins %d" % (late, end, rx.level_db, len(rx.spectrum())), d)
    ok = [i["text"] for i in d] == ["CQ KD7XAB DN36"] and abs(d[0]["dt"]) < 0.6
    t = time.time(); pl.start(y); time.sleep(0.5); pl.stop(); print("stop took %.2fs" % (time.time() - t - 0.5))
finally:
    rx.stop(); pl.stop(); c.terminate(); c.wait()
print("PASS" if ok else "FAIL"); sys.exit(not ok)
