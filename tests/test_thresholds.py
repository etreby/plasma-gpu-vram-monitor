"""Unit tests for the threshold/notification algorithm.

These mirror the QML threshold logic in ``plasmoid/contents/ui/Activity.qml``
(tempState / vramState / badgeState / badgeColor) using plain Python so the
decision logic can be verified with the stdlib test runner (no QML engine or
third-party packages required).
"""
import unittest


def cfg_int(config, key, default):
    value = config.get(key)
    if value is None:
        return default
    return int(value)


def temp_state(card, config):
    temps = [t for t in (card.get("core"), card.get("junction"), card.get("vram")) if t is not None]
    v = max(temps) if temps else None
    if v is None:
        return "ok"
    ct = cfg_int(config, "criticalTemp", 95)
    wt = cfg_int(config, "warningTemp", 80)
    if v >= ct:
        return "critical"
    if v >= wt:
        return "warning"
    return "ok"


def vram_state(card, config):
    total = card.get("total")
    used = card.get("used")
    if not total or used is None:
        return "ok"
    cv = cfg_int(config, "criticalVram", 95)
    wv = cfg_int(config, "warningVram", 80)
    pct = (used / total) * 100
    if pct >= cv:
        return "critical"
    if pct >= wv:
        return "warning"
    return "ok"


def badge_state(card, config):
    ts = temp_state(card, config)
    vs = vram_state(card, config)
    if ts == "critical" or vs == "critical":
        return "critical"
    if ts == "warning" or vs == "warning":
        return "warning"
    return "ok"


def badge_color(state):
    if state == "critical":
        return "red"
    if state == "warning":
        return "yellow"
    return "green"


class ThresholdTests(unittest.TestCase):
    def defaults(self):
        return {"warningTemp": 80, "criticalTemp": 95,
                "warningVram": 80, "criticalVram": 95}

    def test_below_thresholds_is_ok(self):
        card = {"core": 50, "vram": 55, "used": 4096, "total": 8192}
        self.assertEqual(badge_state(card, self.defaults()), "ok")
        self.assertEqual(badge_color("ok"), "green")

    def test_temp_warning_only(self):
        card = {"core": 85, "vram": 55, "used": 4096, "total": 8192}
        self.assertEqual(temp_state(card, self.defaults()), "warning")
        self.assertEqual(badge_state(card, self.defaults()), "warning")
        self.assertEqual(badge_color("warning"), "yellow")

    def test_temp_critical_only(self):
        card = {"core": 99, "vram": 55, "used": 4096, "total": 8192}
        self.assertEqual(temp_state(card, self.defaults()), "critical")
        self.assertEqual(badge_state(card, self.defaults()), "critical")
        self.assertEqual(badge_color("critical"), "red")

    def test_vram_warning_only(self):
        card = {"core": 50, "vram": 55, "used": 7000, "total": 8192}
        self.assertEqual(vram_state(card, self.defaults()), "warning")
        self.assertEqual(badge_state(card, self.defaults()), "warning")

    def test_vram_critical_only(self):
        card = {"core": 50, "vram": 55, "used": 8000, "total": 8192}
        self.assertEqual(vram_state(card, self.defaults()), "critical")
        self.assertEqual(badge_state(card, self.defaults()), "critical")

    def test_critical_dominates_warning(self):
        # Temp critical, VRAM warning -> overall critical.
        card = {"core": 99, "vram": 55, "used": 7000, "total": 8192}
        self.assertEqual(badge_state(card, self.defaults()), "critical")

    def test_junction_drives_thermal_state(self):
        # Core is fine but junction (hotspot) crosses critical.
        card = {"core": 60, "junction": 99, "vram": 55, "used": 4096, "total": 8192}
        self.assertEqual(temp_state(card, self.defaults()), "critical")
        self.assertEqual(badge_state(card, self.defaults()), "critical")

    def test_missing_readings_stay_ok(self):
        card = {"core": None, "vram": None, "used": None, "total": 8192}
        self.assertEqual(badge_state(card, self.defaults()), "ok")
        card = {"core": 50, "vram": 55, "used": None, "total": None}
        self.assertEqual(badge_state(card, self.defaults()), "ok")

    def test_boundary_inclusive(self):
        config = self.defaults()
        card = {"core": 80, "vram": 55, "used": 6554, "total": 8192}  # exactly warning
        self.assertEqual(temp_state(card, config), "warning")
        self.assertEqual(vram_state(card, config), "warning")
        card = {"core": 95, "vram": 55, "used": 7783, "total": 8192}  # >= 95% critical
        self.assertEqual(temp_state(card, config), "critical")
        self.assertEqual(vram_state(card, config), "critical")

    def test_custom_thresholds(self):
        config = {"warningTemp": 70, "criticalTemp": 85,
                  "warningVram": 60, "criticalVram": 75}
        card = {"core": 75, "vram": 55, "used": 5000, "total": 8192}
        self.assertEqual(temp_state(card, config), "warning")
        self.assertEqual(vram_state(card, config), "warning")
        card = {"core": 90, "vram": 55, "used": 7000, "total": 8192}
        self.assertEqual(temp_state(card, config), "critical")
        self.assertEqual(vram_state(card, config), "critical")


class ThrottleTests(unittest.TestCase):
    def test_throttle_allows_first_breach_then_blocks(self):
        # Mirrors thresholdNotifyTimer: lastNotify starts at 0, first breach
        # fires immediately (now - 0 >= throttle), subsequent within throttle
        # are suppressed until throttle elapses.
        throttle_ms = 300 * 1000
        last_notify = {}
        now = 1000 * 1000  # some fixed time
        last_notify["gpu-0"] = 0
        self.assertTrue(now - last_notify["gpu-0"] >= throttle_ms)

        last_notify["gpu-0"] = now
        self.assertFalse(now + 1000 - last_notify["gpu-0"] >= throttle_ms)

        last_notify["gpu-0"] = now - throttle_ms - 1
        self.assertTrue(now - last_notify["gpu-0"] >= throttle_ms)


if __name__ == "__main__":
    unittest.main()
