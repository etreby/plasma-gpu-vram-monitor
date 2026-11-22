from pathlib import Path
import unittest


ROOT = Path(__file__).parents[1]


class PlasmaCompatibilityTests(unittest.TestCase):
    def test_qml_uses_shared_plasma_components_api(self):
        qml = (ROOT / "plasmoid/contents/ui/Activity.qml").read_text()
        self.assertIn("import org.kde.plasma.components 3.0 as PC", qml)
        self.assertNotIn("org.kde.plasma.components 2.0", qml)

    def test_installer_supports_plasma_6_and_plasma_5(self):
        installer = (ROOT / "install.sh").read_text()
        self.assertIn("kpackagetool6", installer)
        self.assertIn("kpackagetool5", installer)
        self.assertIn("--type Plasma/Applet", installer)
        self.assertNotIn("KDE Plasma 5 and kpackagetool5 are required", installer)

    def test_metadata_declares_declarative_applet(self):
        metadata = (ROOT / "plasmoid/metadata.desktop").read_text()
        self.assertIn("X-KDE-ServiceTypes=Plasma/Applet", metadata)
        self.assertIn("X-Plasma-API=declarativeappletscript", metadata)


if __name__ == "__main__":
    unittest.main()
