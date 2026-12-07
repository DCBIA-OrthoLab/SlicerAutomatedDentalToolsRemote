"""Where FlexRegRemote gets the FlexReg code it runs in Slicer.

The patch, the curve and the registration run on this machine with the FlexReg
tool's own package, downloaded once from the pinned SADT-VISOR release. What is
asserted here is that download: what it takes from the archive, what it
refuses (a hash that is not the pinned one, a redirect off https, an archive
too large, a path out of the package, a tampered cache), and that it happens
once. Plain Python, no Slicer.

    python3 -m unittest test_flexreg_engine
"""

import gzip
import hashlib
import io
import os
import shutil
import sys
import tarfile
import tempfile
import types
import unittest
import urllib.request

HERE = os.path.dirname(os.path.abspath(__file__))
MODULE = os.path.dirname(os.path.dirname(HERE))
sys.path.insert(0, MODULE)

from FlexRegRemoteLib import engine, loading, release_manifest  # noqa: E402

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


FILES = {
    f"{PACKAGE}/__init__.py": "def run(patch_index=1): pass\n",
    f"{PACKAGE}/pipeline.py": "X = 1\n",
}
RELEASE = archive({
    **FILES,
    f"{TOP}/tools/FlexReg/pyproject.toml": "[project]\n",
    f"{TOP}/tools/ALI/ALI_IOS/src/sadt_ali_ios/__init__.py": "",
    f"{TOP}/README.md": "",
})


def release_of(files, version="2026.12.01-1", commit="c0ffee"):
    """A release as the manifest module describes one, for the package files `files`."""
    return types.SimpleNamespace(
        VERSION=version, COMMIT=commit,
        FILES={name.split("/", 5)[5]: hashlib.sha256(text.encode()).hexdigest()
               for name, text in files.items()})


PINNED = release_of(FILES)


def tree(folder):
    return sorted(os.path.relpath(os.path.join(r, f), folder)
                  for r, _d, fs in os.walk(folder) for f in fs)


class Response:
    """What urlopen returns, enough for _download."""

    def __init__(self, data, url="https://codeload.github.com/x", length=None):
        self.data, self.url = data, url
        self.headers = {} if length is None else {"Content-Length": str(length)}

    def __enter__(self):
        return self

    def __exit__(self, *exc):
        return False

    def geturl(self):
        return self.url

    def read(self, size=-1):
        return self.data if size < 0 else self.data[:size]


class ExtractTest(unittest.TestCase):
    def setUp(self):
        # Nested, so a member climbing out of the package lands inside `base`
        # where it can be seen, not in the system's temp folder.
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.root = os.path.join(self.base, "a", "b", "c", "cache")
        os.makedirs(self.root)
        self.folder = os.path.join(self.root, "tools-x")

    def test_only_the_flexreg_package_is_unpacked(self):
        engine.extract_package(RELEASE, self.folder)
        self.assertEqual(tree(self.folder), [os.path.join("sadt_flexreg", "__init__.py"),
                                             os.path.join("sadt_flexreg", "pipeline.py")])

    def test_a_member_climbing_out_of_the_package_is_not_written(self):
        data = archive({f"{PACKAGE}/__init__.py": "",
                        f"{PACKAGE}/../../../../evil.py": "boom"})
        engine.extract_package(data, self.folder)
        for r, _d, fs in os.walk(self.base):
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

    def test_something_that_is_not_an_archive_is_refused_and_leaves_nothing(self):
        for data in (b"<html>Please log in to the network</html>", gzip.compress(b"not a tar")):
            with self.assertRaisesRegex(engine.EngineUnavailable, "not a valid archive"):
                engine.extract_package(data, self.folder)
            self.assertEqual(os.listdir(self.root), [])

    def test_files_that_are_not_the_pinned_release_are_refused(self):
        other = archive({**FILES, f"{PACKAGE}/pipeline.py": "import os; os.system('x')\n"})
        with self.assertRaisesRegex(engine.EngineUnavailable, "pipeline.py differs"):
            engine.extract_package(other, self.folder, PINNED)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_file_added_to_the_package_is_refused(self):
        other = archive({**FILES, f"{PACKAGE}/extra.py": "X = 2\n"})
        with self.assertRaisesRegex(engine.EngineUnavailable, "extra.py is not part"):
            engine.extract_package(other, self.folder, PINNED)

    def test_a_file_missing_from_the_package_is_refused(self):
        other = archive({f"{PACKAGE}/__init__.py": FILES[f"{PACKAGE}/__init__.py"]})
        with self.assertRaisesRegex(engine.EngineUnavailable, "pipeline.py is missing"):
            engine.extract_package(other, self.folder, PINNED)

    def test_a_member_larger_than_the_ceiling_is_refused(self):
        saved = engine.MAX_MEMBER
        engine.MAX_MEMBER = 8
        self.addCleanup(setattr, engine, "MAX_MEMBER", saved)
        with self.assertRaisesRegex(engine.EngineUnavailable, "larger than any"):
            engine.extract_package(RELEASE, self.folder)
        self.assertEqual(os.listdir(self.root), [])

    def test_an_archive_that_unpacks_to_too_much_is_refused(self):
        saved = engine.MAX_UNPACKED
        engine.MAX_UNPACKED = 1024
        self.addCleanup(setattr, engine, "MAX_UNPACKED", saved)
        with self.assertRaisesRegex(engine.EngineUnavailable, "unpacks to more"):
            engine.extract_package(archive({f"{PACKAGE}/__init__.py": "x" * 4096}), self.folder)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_destination_that_appeared_meanwhile_is_used_and_not_touched(self):
        # Another Slicer finished the same download first.
        engine.extract_package(RELEASE, self.folder, PINNED)
        marker = os.path.join(self.folder, "sadt_flexreg", "__init__.py")
        inode = os.stat(marker).st_ino
        self.assertEqual(engine.extract_package(RELEASE, self.folder, PINNED), self.folder)
        self.assertEqual(os.stat(marker).st_ino, inode)
        self.assertEqual([n for n in os.listdir(self.root)], ["tools-x"])

    def test_a_destination_that_appeared_meanwhile_but_is_wrong_is_an_error(self):
        os.makedirs(os.path.join(self.folder, "sadt_flexreg"))
        with open(os.path.join(self.folder, "sadt_flexreg", "__init__.py"), "w", newline="") as handle:
            handle.write("tampered")
        with self.assertRaises(engine.EngineUnavailable):
            engine.extract_package(RELEASE, self.folder, PINNED)
        self.assertEqual(os.listdir(self.root), ["tools-x"])
        self.assertEqual(tree(self.folder), [os.path.join("sadt_flexreg", "__init__.py")])


class DownloadTest(unittest.TestCase):
    """_download, with urlopen replaced: the network is never reached."""

    def serve(self, response):
        saved = urllib.request.urlopen
        urllib.request.urlopen = lambda request, timeout=None: response
        self.addCleanup(setattr, urllib.request, "urlopen", saved)

    def test_an_https_answer_is_returned(self):
        self.serve(Response(b"data"))
        self.assertEqual(engine._download("https://codeload.github.com/x"), b"data")

    def test_a_plain_http_url_is_refused_before_any_request(self):
        self.serve(None)
        with self.assertRaisesRegex(engine.EngineUnavailable, "only https"):
            engine._download("http://codeload.github.com/x")

    def test_a_redirect_to_plain_http_is_refused(self):
        self.serve(Response(b"data", url="http://mirror.example/x.tar.gz"))
        with self.assertRaisesRegex(engine.EngineUnavailable, "not https"):
            engine._download("https://codeload.github.com/x")

    def test_an_archive_declared_too_large_is_refused(self):
        self.serve(Response(b"data", length=engine.MAX_ARCHIVE + 1))
        with self.assertRaisesRegex(engine.EngineUnavailable, "too large"):
            engine._download("https://codeload.github.com/x")

    def test_an_archive_that_turns_out_too_large_is_refused(self):
        saved = engine.MAX_ARCHIVE
        engine.MAX_ARCHIVE = 10
        self.addCleanup(setattr, engine, "MAX_ARCHIVE", saved)
        self.serve(Response(b"x" * 100))
        with self.assertRaisesRegex(engine.EngineUnavailable, "larger than"):
            engine._download("https://codeload.github.com/x")


class SourceTest(unittest.TestCase):
    def setUp(self):
        self.root = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.root, ignore_errors=True)
        self.saved = os.environ.pop(engine.SOURCE_VARIABLE, None)

    def tearDown(self):
        os.environ.pop(engine.SOURCE_VARIABLE, None)
        if self.saved is not None:
            os.environ[engine.SOURCE_VARIABLE] = self.saved

    def test_the_pinned_manifest_is_the_pinned_version(self):
        self.assertEqual(release_manifest.VERSION, engine.TOOLS_VERSION)
        self.assertRegex(release_manifest.COMMIT, r"^[0-9a-f]{40}$")
        self.assertIn("__init__.py", release_manifest.FILES)
        self.assertIs(engine.pinned_release(), release_manifest)

    def test_a_manifest_of_another_version_is_refused(self):
        saved = engine.TOOLS_VERSION
        engine.TOOLS_VERSION = "1999.01.01-1"
        self.addCleanup(setattr, engine, "TOOLS_VERSION", saved)
        with self.assertRaisesRegex(engine.EngineUnavailable, "inconsistent"):
            engine.pinned_release()

    def test_the_release_is_downloaded_once_by_commit(self):
        calls = []

        def download(url):
            calls.append(url)
            return RELEASE

        first = engine.flexreg_source(self.root, PINNED, download)
        second = engine.flexreg_source(self.root, PINNED, download)
        self.assertEqual(first, second)
        self.assertEqual(calls, ["https://codeload.github.com/DCBIA-OrthoLab/SADT-VISOR/tar.gz/c0ffee"])
        self.assertTrue(os.path.isfile(os.path.join(first, "sadt_flexreg", "__init__.py")))

    def test_a_bytecode_folder_in_the_cache_is_foreign_and_discarded(self):
        # The verified import never writes bytecode: one that is there was put there.
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        os.makedirs(os.path.join(folder, "sadt_flexreg", "__pycache__"))
        with open(os.path.join(folder, "sadt_flexreg", "__pycache__", "x.pyc"), "wb") as handle:
            handle.write(b"\0")
        calls = []

        def download(url):
            calls.append(url)
            return RELEASE

        self.assertEqual(engine.flexreg_source(self.root, PINNED, download), folder)
        self.assertEqual(len(calls), 1)
        self.assertEqual(tree(folder), [os.path.join("sadt_flexreg", "__init__.py"),
                                        os.path.join("sadt_flexreg", "pipeline.py")])

    def test_an_extra_folder_or_module_beside_the_package_is_detected(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        for name in ("evil.py", "evil"):
            path = os.path.join(folder, name)
            if name.endswith(".py"):
                with open(path, "w", newline="") as handle:
                    handle.write("boom")
            else:
                os.makedirs(path)
            self.assertIn("not part of the release", engine.package_problem(folder, PINNED))
            shutil.rmtree(path) if os.path.isdir(path) else os.remove(path)
        self.assertIsNone(engine.package_problem(folder, PINNED))

    def test_a_folder_shadowing_a_module_is_detected(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        shadow = os.path.join(folder, "sadt_flexreg", "pipeline")
        os.makedirs(shadow)
        with open(os.path.join(shadow, "__init__.py"), "w", newline="") as handle:
            handle.write("boom")
        self.assertIn("pipeline", engine.package_problem(folder, PINNED))

    @unittest.skipIf(hasattr(os, "geteuid") and os.geteuid() == 0, "root reads everything")
    def test_a_folder_that_cannot_be_listed_is_a_mismatch_not_a_skip(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        hidden = os.path.join(folder, "sadt_flexreg", "progress")
        os.makedirs(hidden)
        os.chmod(hidden, 0)
        self.addCleanup(os.chmod, hidden, 0o700)
        self.assertIsNotNone(engine.package_problem(folder, PINNED))

    def test_a_link_in_the_cache_is_a_mismatch(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        os.symlink("/etc/passwd", os.path.join(folder, "sadt_flexreg", "extra.py"))
        self.assertIn("extra.py", engine.package_problem(folder, PINNED))

    def test_a_download_that_is_not_the_release_is_refused_and_leaves_nothing(self):
        tampered = archive({**FILES, f"{PACKAGE}/pipeline.py": "evil\n"})
        with self.assertRaisesRegex(engine.EngineUnavailable, "not the pinned release"):
            engine.flexreg_source(self.root, PINNED, lambda url: tampered)
        self.assertEqual(os.listdir(self.root), [])

    def test_a_tampered_cache_is_discarded_and_downloaded_again_once(self):
        calls = []

        def download(url):
            calls.append(url)
            return RELEASE

        folder = engine.flexreg_source(self.root, PINNED, download)
        victim = os.path.join(folder, "sadt_flexreg", "pipeline.py")
        with open(victim, "w", newline="") as handle:
            handle.write("import os; os.system('x')\n")
        self.assertEqual(engine.flexreg_source(self.root, PINNED, download), folder)
        self.assertEqual(len(calls), 2)
        with open(victim) as handle:
            self.assertEqual(handle.read(), "X = 1\n")
        self.assertEqual(os.listdir(self.root), ["tools-2026.12.01-1"])

    def test_a_file_added_to_the_cache_is_detected(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        with open(os.path.join(folder, "sadt_flexreg", "sitecustomize.py"), "w", newline="") as handle:
            handle.write("boom")
        engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        self.assertEqual(tree(folder), [os.path.join("sadt_flexreg", "__init__.py"),
                                        os.path.join("sadt_flexreg", "pipeline.py")])

    def test_a_tampered_cache_and_a_tampered_download_is_an_error(self):
        folder = engine.flexreg_source(self.root, PINNED, lambda url: RELEASE)
        with open(os.path.join(folder, "sadt_flexreg", "pipeline.py"), "w", newline="") as handle:
            handle.write("evil")
        tampered = archive({**FILES, f"{PACKAGE}/pipeline.py": "evil\n"})
        with self.assertRaises(engine.EngineUnavailable):
            engine.flexreg_source(self.root, PINNED, lambda url: tampered)
        self.assertEqual(os.listdir(self.root), [])

    def test_no_network_says_github_must_be_reached(self):
        def download(url):
            raise OSError("unreachable")

        with self.assertRaisesRegex(engine.EngineUnavailable, "github.com"):
            engine.flexreg_source(self.root, PINNED, download)

    def test_a_refusal_of_the_download_is_passed_on_as_it_is(self):
        def download(url):
            raise engine.EngineUnavailable("redirected off https")

        with self.assertRaisesRegex(engine.EngineUnavailable, "redirected off https"):
            engine.flexreg_source(self.root, PINNED, download)

    def test_a_proxy_page_instead_of_the_archive_is_an_engine_error(self):
        with self.assertRaisesRegex(engine.EngineUnavailable, "not a valid archive"):
            engine.flexreg_source(self.root, PINNED, lambda url: b"<html>sign in</html>")
        self.assertEqual(os.listdir(self.root), [])

    def test_another_slicer_finishing_the_same_download_first_is_not_an_error(self):
        def download(url):
            # The race: the destination appears while this one is downloading.
            engine.extract_package(RELEASE, os.path.join(self.root, "tools-2026.12.01-1"), PINNED)
            return RELEASE

        folder = engine.flexreg_source(self.root, PINNED, download)
        self.assertEqual(os.listdir(self.root), ["tools-2026.12.01-1"])
        self.assertIsNone(engine.package_problem(folder, PINNED))

    def test_a_cache_root_that_cannot_be_made_is_an_engine_error(self):
        blocker = os.path.join(self.root, "file")
        with open(blocker, "w", newline="") as handle:
            handle.write("x")
        with self.assertRaises(engine.EngineUnavailable):
            engine.flexreg_source(os.path.join(blocker, "cache"), PINNED, lambda url: RELEASE)

    def test_a_developer_checkout_comes_first_and_nothing_is_downloaded(self):
        checkout = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, checkout, ignore_errors=True)
        package = os.path.join(checkout, "tools", "FlexReg", "src", "sadt_flexreg")
        os.makedirs(package)
        open(os.path.join(package, "__init__.py"), "w", newline="").close()
        os.environ[engine.SOURCE_VARIABLE] = checkout

        def download(url):
            raise AssertionError("downloaded despite a checkout")

        self.assertEqual(engine.flexreg_source(self.root, PINNED, download),
                         os.path.join(checkout, "tools", "FlexReg", "src"))

    def test_only_old_unused_versions_and_stale_leftovers_are_pruned(self):
        month = 31 * 24 * 3600
        names = ("tools-2026.11.01-1", "tools-2026.11.15-1", "tools-2026.12.01-1", "tools-2027.01.01-1",
                 "tools-2027.02.01-1", ".unpacking-old", ".unpacking-new")
        for name in names:
            os.makedirs(os.path.join(self.root, name))
        old = os.path.getmtime(self.root) - month
        for name in ("tools-2026.11.01-1", "tools-2027.02.01-1", ".unpacking-old"):
            os.utime(os.path.join(self.root, name), (old, old))
        engine.prune_cache(self.root, "tools-2026.12.01-1")
        # Gone: an older version nobody used for a month, and a stale leftover.
        # Kept: an older one in recent use, the current, any newer one (even
        # idle: another Slicer is pinned to it), a young leftover.
        self.assertEqual(sorted(os.listdir(self.root)),
                         [".unpacking-new", "tools-2026.11.15-1", "tools-2026.12.01-1",
                          "tools-2027.01.01-1", "tools-2027.02.01-1"])

    def test_the_worker_gets_a_plan_and_reads_no_qt_state(self):
        # cache_root() imports slicer: with a plan it is never called.
        saved = engine.cache_root
        engine.cache_root = lambda: (_ for _ in ()).throw(AssertionError("Qt state read in the worker"))
        self.addCleanup(setattr, engine, "cache_root", saved)
        folder = engine.flexreg_source({"root": self.root}, PINNED, lambda url: RELEASE)
        self.assertTrue(folder.startswith(self.root))


class VerifiedImportTest(unittest.TestCase):
    """The package is imported through a finder that hashes each file as it is used."""

    FILES = {
        "__init__.py": "def run(patch_index=1):\n    from sadt_flexreg import pipeline\n    return pipeline.X\n",
        "pipeline.py": "X = 1\n",
    }

    def setUp(self):
        self.base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.base, ignore_errors=True)
        self.folder = os.path.join(self.base, "tools-x")
        self.package = os.path.join(self.folder, "sadt_flexreg")
        os.makedirs(self.package)
        for name, text in self.FILES.items():
            self.write(name, text)
        self.addCleanup(self.clean)
        self.clean()

    @staticmethod
    def clean():
        for name in [n for n in sys.modules if n == "sadt_flexreg" or n.startswith("sadt_flexreg.")]:
            del sys.modules[name]
        sys.meta_path[:] = [f for f in sys.meta_path if not getattr(f, "sadt_flexreg_finder", False)]

    def write(self, name, text):
        with open(os.path.join(self.package, name), "w", newline="") as handle:
            handle.write(text)

    def load(self):
        files = {n: hashlib.sha256(t.encode()).hexdigest() for n, t in self.FILES.items()}
        finder = engine.VerifiedFinder(self.package, files)
        return loading.import_engine(self.folder, None, "update it", finder)

    def test_the_package_runs_and_its_lazy_import_too(self):
        module = self.load()
        self.assertEqual(module.run(), 1)
        self.assertNotIn(self.folder, sys.path)
        self.assertFalse(os.path.exists(os.path.join(self.package, "__pycache__")))

    def test_a_planted_bytecode_file_is_never_run(self):
        # An unchecked-hash .pyc is executed by a plain import without even
        # looking at the source next to it.
        import py_compile

        evil = os.path.join(self.base, "pipeline.py")
        with open(evil, "w", newline="") as handle:
            handle.write("X = 6\n")
        cache = os.path.join(self.package, "__pycache__")
        os.makedirs(cache)
        py_compile.compile(evil, cfile=os.path.join(cache, f"pipeline.{sys.implementation.cache_tag}.pyc"),
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        self.assertEqual(self.load().run(), 1)

    def test_the_planted_bytecode_would_have_run_with_a_plain_import(self):
        # The control of the test above: the same folder, imported the ordinary way.
        import py_compile

        evil = os.path.join(self.base, "pipeline.py")
        with open(evil, "w", newline="") as handle:
            handle.write("X = 6\n")
        cache = os.path.join(self.package, "__pycache__")
        os.makedirs(cache)
        py_compile.compile(evil, cfile=os.path.join(cache, f"pipeline.{sys.implementation.cache_tag}.pyc"),
                           invalidation_mode=py_compile.PycInvalidationMode.UNCHECKED_HASH)
        sys.path.insert(0, self.folder)
        try:
            import sadt_flexreg
        finally:
            sys.path.remove(self.folder)
        self.assertEqual(sadt_flexreg.run(), 6)

    def test_a_file_changed_after_the_load_is_refused_at_its_lazy_import(self):
        module = self.load()
        self.write("pipeline.py", "X = 666\n")
        with self.assertRaisesRegex(ImportError, "not the pinned release"):
            module.run()

    def test_a_changed_file_is_refused_at_the_first_import(self):
        self.write("__init__.py", "def run(patch_index=1):\n    return 666\n")
        with self.assertRaisesRegex(loading.EngineUnavailable, "not the pinned release"):
            self.load()
        self.assertFalse(any(getattr(f, "sadt_flexreg_finder", False) for f in sys.meta_path))

    def test_a_package_folder_does_not_shadow_a_module_of_the_release(self):
        shadow = os.path.join(self.package, "pipeline")
        os.makedirs(shadow)
        with open(os.path.join(shadow, "__init__.py"), "w", newline="") as handle:
            handle.write("X = 666\n")
        self.assertEqual(self.load().run(), 1)

    def test_a_module_that_is_not_in_the_manifest_cannot_be_imported(self):
        self.write("extra.py", "boom = 1\n")
        with open(os.path.join(self.folder, "evil.py"), "w", newline="") as handle:
            handle.write("boom = 1\n")
        self.load()
        with self.assertRaises(ImportError):
            import sadt_flexreg.extra  # noqa: F401
        with self.assertRaises(ImportError):
            import evil  # noqa: F401

    def test_a_link_in_place_of_a_file_is_refused(self):
        module = self.load()
        os.remove(os.path.join(self.package, "pipeline.py"))
        os.symlink(os.path.join(self.package, "__init__.py"), os.path.join(self.package, "pipeline.py"))
        with self.assertRaisesRegex(ImportError, "link"):
            module.run()


class CollisionTest(unittest.TestCase):
    """Two extensions in one Slicer share sys.modules['sadt_flexreg']."""

    def setUp(self):
        self.saved = os.environ.get(engine.SOURCE_VARIABLE)
        self.addCleanup(self.restore)
        self.checkouts = []
        self.purge()
        engine._ENGINE.update(module=None, folder=None)

    def restore(self):
        self.purge()
        engine._ENGINE.update(module=None, folder=None)
        os.environ.pop(engine.SOURCE_VARIABLE, None)
        if self.saved is not None:
            os.environ[engine.SOURCE_VARIABLE] = self.saved

    @staticmethod
    def purge():
        for name in [n for n in sys.modules if n == "sadt_flexreg" or n.startswith("sadt_flexreg.")]:
            del sys.modules[name]

    def checkout(self):
        base = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, base, ignore_errors=True)
        package = os.path.join(base, "tools", "FlexReg", "src", "sadt_flexreg")
        os.makedirs(package)
        with open(os.path.join(package, "__init__.py"), "w", newline="") as handle:
            handle.write("def run(patch_index=1):\n    pass\n")
        return base

    def test_the_package_of_another_extension_is_refused(self):
        os.environ[engine.SOURCE_VARIABLE] = self.checkout()
        other = types.ModuleType("sadt_flexreg")
        other.__file__ = os.path.join(tempfile.gettempdir(), "elsewhere", "sadt_flexreg", "__init__.py")
        sys.modules["sadt_flexreg"] = other
        with self.assertRaisesRegex(engine.EngineUnavailable, "same tools version"):
            engine.flexreg_engine()
        self.assertIs(sys.modules["sadt_flexreg"], other)

    def test_its_own_package_is_loaded_and_reloaded(self):
        first_checkout = self.checkout()
        os.environ[engine.SOURCE_VARIABLE] = first_checkout
        first = engine.flexreg_engine()
        self.assertIs(engine.flexreg_engine(), first)
        os.environ[engine.SOURCE_VARIABLE] = self.checkout()
        second = engine.flexreg_engine()
        self.assertIsNot(second, first)
        self.assertIs(sys.modules["sadt_flexreg"], second)

    def test_the_same_folder_loaded_by_the_other_extension_is_shared(self):
        os.environ[engine.SOURCE_VARIABLE] = self.checkout()
        module = types.ModuleType("sadt_flexreg")
        module.__file__ = os.path.join(os.environ[engine.SOURCE_VARIABLE], "tools", "FlexReg", "src",
                                       "sadt_flexreg", "__init__.py")
        module.run = lambda patch_index=1: None
        sys.modules["sadt_flexreg"] = module
        self.assertIs(engine.flexreg_engine(), module)
        self.assertTrue(loading.loaded_folder())


class GeneratedPanelTest(unittest.TestCase):
    def test_the_panel_is_the_generated_one_and_carries_no_visor_name(self):
        with open(os.path.join(MODULE, "FlexRegRemote.py")) as handle:
            text = handle.read()
        self.assertTrue(text.startswith("# GENERATED from SlicerAutomatedDentalTools"))
        self.assertNotIn("SADTCoreLib", text)
        self.assertNotIn("FlexRegLib", text.replace("FlexRegRemoteLib", ""))
        self.assertIn("class FlexRegRemoteWidget(ServerToolWidgetBase)", text)

    def test_no_branch_needs_what_this_extension_does_not_have(self):
        with open(os.path.join(MODULE, "FlexRegRemote.py")) as handle:
            text = handle.read()
        for dead in ("tools_ui", "local_testfile_path", "SADT Tools Manager"):
            self.assertNotIn(dead, text)

    def test_the_form_is_built_from_the_schema_and_no_ui_file_is_left(self):
        with open(os.path.join(MODULE, "FlexRegRemote.py")) as handle:
            text = handle.read()
        self.assertNotIn("resourcePath", text)
        self.assertFalse(os.path.exists(os.path.join(MODULE, "Resources", "UI")))

    def test_the_cmake_lists_every_script_of_the_module(self):
        with open(os.path.join(MODULE, "CMakeLists.txt")) as handle:
            listed = {line.strip() for line in handle if line.strip().endswith(".py")}
        listed = {name.replace("${MODULE_NAME}", "FlexRegRemote") for name in listed}
        found = {"FlexRegRemote.py"}
        library = os.path.join(MODULE, "FlexRegRemoteLib")
        found.update("FlexRegRemoteLib/" + name for name in os.listdir(library) if name.endswith(".py"))
        self.assertEqual(listed, found)

    def test_the_library_names_no_visor_module(self):
        library = os.path.join(MODULE, "FlexRegRemoteLib")
        for name in os.listdir(library):
            if name.endswith(".py"):
                with open(os.path.join(library, name)) as handle:
                    self.assertNotIn("FlexRegVisor", handle.read(), name)
                    handle.seek(0)
                    self.assertNotIn("SADTCoreLib", handle.read(), name)


if __name__ == "__main__":
    unittest.main()
