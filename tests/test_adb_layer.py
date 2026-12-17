"""Uji AdbDevice dengan binary `adb` palsu (menguji perintah yang dikirim & parsing output dumpsys)."""
import stat
import sys
import textwrap

from radar.adb import AdbDevice

FAKE_ADB = textwrap.dedent('''\
    #!{py}
    import os, sys
    log = os.environ["FAKE_ADB_LOG"]
    args = sys.argv[1:]
    with open(log, "a") as f:
        f.write(repr(args) + "\\n")
    if args[:1] == ["-s"]:
        args = args[2:]
    if args[0] == "connect":
        print("connected to " + args[1]); sys.exit(0)
    if args[0] == "get-state":
        print("device"); sys.exit(0)
    if args[0] == "exec-out" and args[1] == "cat":
        sys.stdout.write(open(os.environ["FAKE_ADB_XML"]).read()); sys.exit(0)
    if args[0] == "exec-out" and args[1] == "screencap":
        sys.stdout.buffer.write(b"\\x89PNG fake"); sys.exit(0)
    if args[0] == "shell":
        cmd = args[1]
        if cmd.startswith("uiautomator dump"):
            print("UI hierchary dumped to: /sdcard/radar_dump.xml")
        elif cmd == "wm size":
            print("Physical size: 1080x2400\\nOverride size: 720x1600")
        elif cmd == "dumpsys battery":
            print("Current Battery Service state:\\n  AC powered: false\\n  level: 76\\n  temperature: 334")
        elif cmd == "dumpsys power":
            print("  mWakefulness=Awake")
        elif cmd == "dumpsys window":
            print("  isKeyguardShowing=false\\n  mCurrentFocus=Window{{a1b2 u0 com.shopee.id/com.shopee.app.ui.home.HomeActivity_}}")
        elif cmd.startswith("pm list packages"):
            print("package:com.shopee.id")
        elif cmd.startswith("am start"):
            print("Starting: Intent {{ act=android.intent.action.VIEW }}\\nStatus: ok")
        sys.exit(0)
    sys.exit(1)
    ''')


def _setup(tmp_path, monkeypatch):
    adb = tmp_path / "adb"
    adb.write_text(FAKE_ADB.format(py=sys.executable))
    adb.chmod(adb.stat().st_mode | stat.S_IEXEC)
    log = tmp_path / "log.txt"
    xml = tmp_path / "d.xml"
    xml.write_text('<?xml version="1.0"?><hierarchy rotation="0"><node text="x" bounds="[0,0][1,1]"/></hierarchy>')
    monkeypatch.setenv("FAKE_ADB_LOG", str(log))
    monkeypatch.setenv("FAKE_ADB_XML", str(xml))
    return str(adb), log


def test_adb_commands_and_parsing(tmp_path, monkeypatch):
    adb, log = _setup(tmp_path, monkeypatch)
    d = AdbDevice("100.64.0.5:5555", adb_path=adb)
    d.connect()
    assert "<hierarchy" in d.dump_ui()
    assert d.screencap().startswith(b"\x89PNG")
    assert d.screen_size() == (720, 1600)          # override size dipakai
    h = d.health()
    assert (h.battery_level, h.battery_temp_c, h.screen_on, h.keyguard_showing, h.focused_package) == \
        (76, 33.4, True, False, "com.shopee.id")
    assert d.is_installed("com.shopee.id") and not d.is_installed("com.tokopedia.tkpd")
    d.open_url("https://shopee.co.id/toko_a?x=1&y=2", "com.shopee.id")
    d.tap(10, 20)
    d.swipe(1, 2, 3, 4, 500)
    calls = log.read_text().splitlines()
    assert all("'-s', '100.64.0.5:5555'" in c for c in calls if "connect" not in c)
    am = [c for c in calls if "am start" in c][0]
    # URL dikutip untuk shell HP (karakter & tidak memecah perintah)
    assert "-d 'https://shopee.co.id/toko_a?x=1&y=2' -p com.shopee.id" in am
    assert any("input tap 10 20" in c for c in calls)
    assert any("input swipe 1 2 3 4 500" in c for c in calls)
