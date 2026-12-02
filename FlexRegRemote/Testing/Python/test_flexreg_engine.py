"""Where FlexRegRemote gets the FlexReg code it runs in Slicer.

The patch, the curve and the registration run on this machine with the FlexReg
tool's own package, downloaded once from the pinned SADT-VISOR release. What is
asserted here is that download: what it takes from the archive, what it
refuses, and that it happens once. Plain Python, no Slicer.

    python3 -m unittest test_flexreg_engine
"""

import io
import os
import sys
import tarfile
import tempfile
import unittest

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, MODULE)

from FlexRegRemoteLib import engine  # noqa: E402

TOP = "SADT-VISOR-tools-2026.12.01-1"
PACKAGE = f"{TOP}/tools/FlexReg/src/sadt_flexreg"


def archive(files, links=()):
    """A release-like .tar.gz holding `files` {name: text} and symlinks `links`."""
    data = io.BytesIO()
    with tarfile.open(fileobj=data, mode="w:gz") as tar:
        for name, text in files.items():
            raw = text.encode()
            info = tarfile.TarInfo(name)
            info.size = len(raw)
            tar.addfile(info, io.BytesIO(raw))
        for name, target in links:
            info = tarfile.TarInfo(name)
            info.type = tarfile.SYMTYPE
            info.linkname = target
            tar.addfile(info)
    return data.getvalue()


RELEASE = archive({
    f"{PACKAGE}/__init__.py": "def run(patch_index=1): pass\n",
    f"{PACKAGE}/pipeline.py": "X = 1\n",
    f"{TOP}/tools/FlexReg/pyproject.toml": "[project]\n",
    f"{TOP}/tools/ALI/ALI_IOS/src/sadt_ali_ios/__init__.py": "",
    f"{TOP}/README.md": "",
})


class ExtractTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.folder = os.path.join(self.root, "tools-x")

    def test_only_the_flexreg_package_is_unpacked(self):
        engine.extract_package(RELEASE, self.folder)
        found = sorted(os.path.relpath(os.path.join(r, f), self.folder)
                       for r, _d, fs in os.walk(self.folder) for f in fs)
        self.assertEqual(found, [os.path.join("sadt_flexreg", "__init__.py"),
                                 os.path.join("sadt_flexreg", "pipeline.py")])

    def test_a_member_climbing_out_of_the_package_is_not_written(self):
        data = archive({f"{PACKAGE}/__init__.py": "",
                        f"{PACKAGE}/../../../../evil.py": "boom"})
        engine.extract_package(data, self.folder)
        for r, _d, fs in os.walk(self.root):
            self.assertNotIn("evil.py", fs)

    def test_a_link_is_not_followed(self):
        data = archive({f"{PACKAGE}/__init__.py": ""},
                       links=[(f"{PACKAGE}/escape.py", "/etc/passwd")])
        engine.extract_package(data, self.folder)
        self.assertFalse(os.path.lexists(os.path.join(self.folder, "sadt_flexreg", "escape.py")))

    def test_an_archive_without_the_package_is_refused_and_leaves_nothing(self):
        data = archive({f"{TOP}/README.md": ""})
        with self.assertRaises(engine.EngineUnavailable):
            engine.extract_package(data, self.folder)
        self.assertEqual(os.listdir(self.root), [])


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.saved = os.environ.pop(engine.SOURCE_VARIABLE, None)

    def tearDown(self):
        os.environ.pop(engine.SOURCE_VARIABLE, None)
        if self.saved is not None:
            os.environ[engine.SOURCE_VARIABLE] = self.saved

    def test_the_release_is_downloaded_once(self):
        calls = []

        def download(url):
            calls.append(url)
            return RELEASE

        first = engine.flexreg_source(self.root, "2026.12.01-1", download)
        second = engine.flexreg_source(self.root, "2026.12.01-1", download)
        self.assertEqual(first, second)
        self.assertEqual(calls, ["https://codeload.github.com/DCBIA-OrthoLab/SADT-VISOR"
                                 "/tar.gz/refs/tags/tools-2026.12.01-1"])
        self.assertTrue(os.path.isfile(os.path.join(first, "sadt_flexreg", "__init__.py")))

    def test_no_network_says_github_must_be_reached(self):
        def download(url):
            raise OSError("unreachable")

        with self.assertRaisesRegex(engine.EngineUnavailable, "github.com"):
            engine.flexreg_source(self.root, "2026.12.01-1", download)

    def test_a_developer_checkout_comes_first_and_nothing_is_downloaded(self):
        checkout = tempfile.mkdtemp()
        package = os.path.join(checkout, "tools", "FlexReg", "src", "sadt_flexreg")
        os.makedirs(package)
        open(os.path.join(package, "__init__.py"), "w").close()
        os.environ[engine.SOURCE_VARIABLE] = checkout

        def download(url):
            raise AssertionError("downloaded despite a checkout")

        self.assertEqual(engine.flexreg_source(self.root, "x", download),
                         os.path.join(checkout, "tools", "FlexReg", "src"))


class GeneratedPanelTest(unittest.TestCase):
    def test_the_panel_is_the_generated_one_and_carries_no_visor_name(self):
        text = open(os.path.join(MODULE, "FlexRegRemote.py")).read()
        self.assertTrue(text.startswith("# GENERATED from SlicerAutomatedDentalTools"))
        self.assertNotIn("SADTCoreLib", text)
        self.assertNotIn("FlexRegLib", text.replace("FlexRegRemoteLib", ""))
        self.assertIn("class FlexRegRemoteWidget(ServerToolWidgetBase)", text)


if __name__ == "__main__":
    unittest.main()
