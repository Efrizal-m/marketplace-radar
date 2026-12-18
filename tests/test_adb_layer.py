"""Uji AdbDevice dengan binary `adb` palsu (menguji perintah yang dikirim & parsing output dumpsys)."""
import os
import stat
import sys
import textwrap
import types

import pytest

from radar.adb import AdbDevice, AdbError
from radar.config import load_config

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
        elif "motionevent" in cmd and os.environ.get("FAKE_ADB_NO_MOTIONEVENT"):
            print("Error: Unknown command: motionevent")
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


def test_drag_holds_before_release_and_falls_back_to_swipe(tmp_path, monkeypatch):
    adb, log = _setup(tmp_path, monkeypatch)
    d = AdbDevice("100.64.0.5:5555", adb_path=adb)
    d.drag(500, 1300, 504, 600, 400)
    cmd = [c for c in log.read_text().splitlines() if "motionevent" in c][0]
    # sentuh 48 px di bawah titik mulai (melewati touch slop), geser, DIAM 0,4 detik, baru lepas: tanpa meluncur
    assert "input motionevent DOWN 500 1348; input motionevent MOVE 500 1300; " in cmd
    assert "input motionevent MOVE 504 600; sleep 0.40; input motionevent UP 504 600" in cmd
    # Android < 11 (tanpa motionevent): pakai swipe biasa, dan seterusnya langsung swipe
    monkeypatch.setenv("FAKE_ADB_NO_MOTIONEVENT", "1")
    d.drag(500, 1300, 504, 600, 400)
    d.drag(500, 1300, 504, 700, 400)
    calls = log.read_text().splitlines()
    assert sum("motionevent" in c for c in calls) == 2
    assert any("input swipe 500 1300 504 600 600" in c for c in calls)
    assert any("input swipe 500 1300 504 700 600" in c for c in calls)


# ---------------------------------------------------------------- pembaca layar uiautomator2 (paket tiruan)
U2_XML = ('<?xml version="1.0"?><hierarchy rotation="0"><node text="dari u2" package="com.shopee.id" '
          'bounds="[0,0][1,1]"/></hierarchy>')


class FakeU2Device:
    """Meniru uiautomator2.Device: server, configurator (tunggu layar diam), dump, stop."""

    def __init__(self, calls):
        self.calls = calls
        self.conf = {"waitForIdleTimeout": 10000, "waitForSelectorTimeout": 0}
        dev = self

        class RPC:
            def getConfigurator(self):
                return dict(dev.conf)

            def setConfigurator(self, conf):
                dev.conf = conf

        self.jsonrpc = RPC()

    def start_uiautomator(self):
        self.calls.append("start")

    def dump_hierarchy(self, compressed=False, pretty=False, max_depth=None, root_in_active=None):
        self.calls.append(("dump", compressed, root_in_active))
        return U2_XML

    def stop_uiautomator(self):
        self.calls.append("stop")


def _fake_u2(monkeypatch, connect_error=None, fail_first=None):
    calls: list = []
    dev = FakeU2Device(calls)
    mod = types.ModuleType("uiautomator2")

    def connect(serial=None, port=9008, timeout=None):
        calls.append(("connect", serial, timeout))
        calls.append(("port", port))
        if connect_error:
            raise connect_error
        if fail_first and len([c for c in calls if c[0] == "connect"]) == 1:
            raise fail_first
        return dev

    mod.connect = connect
    monkeypatch.setitem(sys.modules, "uiautomator2", mod)
    return dev, calls


def _adb_calls(log):
    return log.read_text().splitlines() if log.exists() else []


def test_uiautomator2_reader_started_once_and_stopped(tmp_path, monkeypatch):
    adb, log = _setup(tmp_path, monkeypatch)
    for var in ("ADBUTILS_ADB_PATH", "U2_APK_PATH"):
        monkeypatch.setenv(var, "x")
        monkeypatch.delenv(var)                          # dipulihkan (tidak ada) setelah test
    u2dev, calls = _fake_u2(monkeypatch)
    d = AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="auto", idle_timeout_ms=1200)
    assert "dari u2" in d.dump_ui() and "dari u2" in d.dump_ui()
    assert [c for c in calls if c[0] == "connect"] == [("connect", "100.64.0.5:5555", 30.0)]  # server sekali
    assert calls.count("start") == 1
    assert ("dump", False, True) in calls                # hanya jendela aktif, seperti `uiautomator dump`
    assert u2dev.conf["waitForIdleTimeout"] == 1200      # tunggu layar diam dibatasi
    assert os.environ["ADBUTILS_ADB_PATH"] == adb        # adbutils memakai binary adb yang sama
    # server di port acak (bukan 9008 yang dikenal), APK di folder 0700 yang tidak bisa dibuka aplikasi lain
    port = [c[1] for c in calls if c[0] == "port"][0]
    assert port != 9008 and 20000 <= port <= 32000      # di bawah port efemeral Android (32768–60999)
    assert os.environ["U2_APK_PATH"] == "/data/local/tmp/.radar/u2.apk"
    shell = [c for c in _adb_calls(log) if "mkdir -p /data/local/tmp/.radar" in c]
    assert shell and "chmod 700" in shell[0] and "pkill -f '[c]om.github.uiautomator2.Console'" in shell[0]
    d.close()
    d.close()
    assert calls.count("stop") == 1
    assert len([c for c in _adb_calls(log) if "rmdir /data/local/tmp/u2" in c]) == 1  # folder kosong server dihapus
    assert not any("uiautomator dump" in c for c in _adb_calls(log))


def test_auto_falls_back_to_uiautomator_dump(tmp_path, monkeypatch):
    adb, log = _setup(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "uiautomator2", None)  # paket tidak terpasang -> ImportError
    d = AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="auto")
    assert "<hierarchy" in d.dump_ui()
    # pesan galat uiautomator (stderr) ikut terbaca untuk log
    assert any("uiautomator dump /sdcard/radar_dump.xml 2>&1" in c for c in _adb_calls(log))
    d.close()

    _, calls = _fake_u2(monkeypatch, connect_error=RuntimeError("UiAutomationService already registered"))
    d = AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="auto")
    assert "<hierarchy" in d.dump_ui() and "<hierarchy" in d.dump_ui()
    assert len([c for c in calls if c[0] == "connect"]) == 2   # dicoba ulang sekali saat mulai, tidak tiap baca


def test_uiautomator2_retries_once_on_busy_port(tmp_path, monkeypatch):
    """Port acak bentrok dengan koneksi aplikasi lain (EADDRINUSE di HP uji): coba sekali lagi di port lain."""
    adb, _ = _setup(tmp_path, monkeypatch)
    _, calls = _fake_u2(monkeypatch, fail_first=RuntimeError("bind failed: EADDRINUSE (Address already in use)"))
    d = AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="uiautomator2")
    assert "dari u2" in d.dump_ui()
    assert len([c for c in calls if c[0] == "connect"]) == 2 and calls.count("start") == 1
    d.close()


def test_uiautomator2_required_raises(tmp_path, monkeypatch):
    adb, _ = _setup(tmp_path, monkeypatch)
    monkeypatch.setitem(sys.modules, "uiautomator2", None)
    with pytest.raises(AdbError, match="belum terpasang"):
        AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="uiautomator2").dump_ui()
    _fake_u2(monkeypatch, connect_error=RuntimeError("boom"))
    with pytest.raises(AdbError, match="gagal dijalankan"):
        AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="uiautomator2").dump_ui()


def test_cli_backend_ignores_uiautomator2(tmp_path, monkeypatch):
    adb, log = _setup(tmp_path, monkeypatch)
    _, calls = _fake_u2(monkeypatch)
    d = AdbDevice("100.64.0.5:5555", adb_path=adb, ui_backend="cli")
    assert "<hierarchy" in d.dump_ui()
    assert calls == [] and any("uiautomator dump" in c for c in _adb_calls(log))
    with pytest.raises(ValueError):
        AdbDevice(ui_backend="appium")


def test_config_ui_backend_and_load_wait(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('[device]\nui_backend = "appium"\n')
    with pytest.raises(ValueError, match="ui_backend"):
        load_config(str(p))
    p.write_text('[device]\nui_backend = "cli"\nidle_timeout_ms = 900\n[pacing]\nload_timeout_s = 0\n')
    cfg = load_config(str(p))
    assert (cfg.device.ui_backend, cfg.device.idle_timeout_ms, cfg.pacing.load_timeout_s) == ("cli", 900, 0)
