"""Where FlexRegRemote gets the FlexReg code it runs in Slicer.

The patch, the curve and the registration run in Slicer with the FlexReg
tool's own package, `sadt_flexreg`: numpy and vtk, about a second on an arch,
and the same on every OS. Only `flexreg_source` differs between the two
extensions; `flexreg_engine` and everything that calls it are the same.

Here (Automated Dental Tools Remote), there is no tools folder on this
computer: the tools run on a server. The code comes from the SADT-VISOR
release this extension is pinned to, downloaded once from GitHub (the
archive is about 2.6 MB, of which only the FlexReg package is kept, about
100 KB) into Slicer's cache. A developer's checkout (SADT_VISOR_SOURCE) takes
precedence, as it does in the other extension.

That code is then executed, so it is not trusted because of where it came
from: it is fetched by commit, not by tag (a tag can be moved), and every file
of the package must match the sha256 recorded in `release_manifest.py`, right
after the download and again each time it is loaded from the cache. Anything
else is discarded. The import itself is verified too (verified_import.py): each
file is hashed again at the moment it is imported, lazy submodules included,
and nothing of the cache folder is on sys.path.

Nothing in this module touches Qt from a worker thread: `plan_source` reads
Slicer's cache path on the main thread, the rest takes plain paths.
"""

import gzip
import hashlib
import io
import os
import re
import shutil
import tarfile
import tempfile
import time
import urllib.request
import zlib

from FlexRegRemoteLib import release_manifest
from FlexRegRemoteLib.loading import EngineUnavailable, import_engine, is_current
from FlexRegRemoteLib.verified_import import VerifiedFinder

TOOL = "FlexReg"

# The SADT-VISOR tools release whose FlexReg code this panel runs. It needs a
# FlexReg without torch, with `patch_index`, the `Curve` mode and `also_move`:
# an older release is refused by flexreg_engine with a message saying so.
#
# To move to a newer release, run, from the repository root:
#
#     python3 FlexRegRemote/maintainers/update_flexreg_release.py <version>
#
# It looks the tag's commit up, downloads that commit, and rewrites both this
# line and FlexRegRemoteLib/release_manifest.py (commit and sha256 of each
# file of the package). Review the diff of the manifest: it is the code this
# extension will execute on every user's computer.
TOOLS_VERSION = "2026.12.02-2"

REPOSITORY = "DCBIA-OrthoLab/SADT-VISOR"
ARCHIVE_URL = "https://codeload.github.com/{repo}/tar.gz/{commit}"
SOURCE_VARIABLE = "SADT_VISOR_SOURCE"

UPDATE_HINT = "update the Automated Dental Tools Remote extension"

# Inside the release archive: <top>/tools/FlexReg/src/sadt_flexreg/...
PACKAGE_PATH = ("tools", TOOL, "src", "sadt_flexreg")

# Ceilings on what the network can make this extension write or hold: the
# whole archive (about 2.6 MB today), what it unpacks to (7 MB), each file of
# the package (the largest is 15 KB) and the package as a whole.
MAX_ARCHIVE = 50 * 1024 * 1024
MAX_UNPACKED = 256 * 1024 * 1024
MAX_MEMBER = 5 * 1024 * 1024
MAX_PACKAGE = 20 * 1024 * 1024

# Staging and discarded folders older than this are leftovers of a crashed run.
STALE_SECONDS = 24 * 3600

# An older release's folder is removed only once nobody has used it for this
# long: the cache folder may be shared with other Slicer installs pinned to
# another version. A successful load touches the folder in use.
OLD_VERSION_SECONDS = 30 * 24 * 3600

_ENGINE = {"module": None, "folder": None}


def cache_root():
    """Slicer's cache folder, where the downloaded code is kept."""
    import slicer

    return os.path.join(slicer.app.cachePath, "FlexRegRemote")


def pinned_release():
    """The release this extension is pinned to: version, commit, sha256 of each file."""
    if release_manifest.VERSION != TOOLS_VERSION:
        raise EngineUnavailable(
            f"the FlexReg release manifest is for {release_manifest.VERSION}, the extension "
            f"is pinned to {TOOLS_VERSION}: this installation is inconsistent, "
            f"{UPDATE_HINT}.")
    return release_manifest


def _download(url, timeout=60.0):
    if not url.startswith("https://"):
        raise EngineUnavailable(f"Refusing to download FlexReg from {url}: only https is used.")
    request = urllib.request.Request(url, headers={"User-Agent": "sadt-slicer-client"})
    # Called only with ARCHIVE_URL, a fixed https URL, and https is checked above.
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        # A redirect may have led anywhere, plain http included: look at where
        # the answer really comes from before reading a byte of it.
        final = response.geturl()
        if not final.startswith("https://"):
            raise EngineUnavailable(
                f"Refusing the FlexReg download: it was redirected to {final.split('?')[0]}, "
                "which is not https.")
        declared = response.headers.get("Content-Length")
        if declared and declared.isdigit() and int(declared) > MAX_ARCHIVE:
            raise EngineUnavailable(f"Refusing the FlexReg download: {declared} bytes is too large.")
        data = response.read(MAX_ARCHIVE + 1)
    if len(data) > MAX_ARCHIVE:
        raise EngineUnavailable("Refusing the FlexReg download: it is larger than "
                                f"{MAX_ARCHIVE // (1024 * 1024)} MB.")
    return data


def _raise(error):
    raise error


def scan_package(package):
    """(files, folders) of `package`: {relative path: sha256}, and the relative folder names.

    A folder that cannot be listed raises (os.walk would skip it silently, and
    a `progress/` package there would shadow `progress.py`). A link, or
    anything that is neither a plain file nor a folder, is reported under its
    own name with a hash no manifest holds, so it never matches. `__pycache__`
    is not left out: the verified import never writes one, so one is foreign.
    """
    found, folders = {}, set()
    for current, names, files in os.walk(package, onerror=_raise):
        for name in names:
            path = os.path.join(current, name)
            relative = os.path.relpath(path, package).replace(os.sep, "/")
            folders.add(relative)
            if os.path.islink(path):
                found[relative] = "link"
        for name in files:
            path = os.path.join(current, name)
            relative = os.path.relpath(path, package).replace(os.sep, "/")
            if os.path.islink(path) or not os.path.isfile(path):
                found[relative] = "link"
                continue
            digest = hashlib.sha256()
            with open(path, "rb") as handle:
                for block in iter(lambda: handle.read(1 << 16), b""):
                    digest.update(block)
            found[relative] = digest.hexdigest()
    return found, folders


def hash_package(package):
    """{relative posix path: sha256} of every file under `package`."""
    return scan_package(package)[0]


def package_problem(folder, release):
    """Why `folder/sadt_flexreg` is not the pinned release, None when it is.

    Nothing else may be in `folder` either: it is never on sys.path, but a
    stray module there is still not part of what was pinned.
    """
    package = os.path.join(folder, "sadt_flexreg")
    if not os.path.isdir(package):
        return "the package is missing"
    try:
        extra = [name for name in os.listdir(folder) if name != "sadt_flexreg"]
        found, folders = scan_package(package)
    except OSError as error:
        return f"the package cannot be read ({error})"
    if extra:
        return f"{extra[0]} is not part of the release"
    expected = release.FILES
    expected_folders = {"/".join(name.split("/")[:i]) for name in expected
                        for i in range(1, len(name.split("/")))}
    for name in sorted(folders - expected_folders):
        return f"the folder {name} is not part of the release"
    for name in sorted(set(found) | set(expected)):
        if name not in found:
            return f"{name} is missing"
        if name not in expected:
            return f"{name} is not part of the release"
        if found[name] != expected[name]:
            return f"{name} differs from the release"
    for name in sorted(expected_folders - folders):
        return f"the folder {name} is missing"
    return None


def _discard(path):
    """Remove a folder this extension owns and found wrong.

    Renamed away first: the name is then free at once for the new copy even if
    a file of the old one is still open (Windows), and what is deleted is no
    longer where anybody looks for it.
    """
    aside = tempfile.mkdtemp(dir=os.path.dirname(path), prefix=".discarded-")
    try:
        os.rename(path, os.path.join(aside, "old"))
    except OSError as error:
        raise EngineUnavailable(
            f"the cached FlexReg code is not the pinned release and cannot be removed ({error}). "
            f"Delete {path} and try again.") from error
    finally:
        shutil.rmtree(aside, ignore_errors=True)


def extract_package(data, destination, release=None):
    """Unpack `sadt_flexreg` out of a release archive into `destination/sadt_flexreg`.

    Only regular files under <top>/tools/FlexReg/src/sadt_flexreg are taken,
    and every name is checked to stay inside that folder: an archive is data
    from the network, and a member named `../x` or a link must not write
    anywhere else. Unpacked into a folder of its own beside the final place,
    checked against `release` when given, then renamed into it: a download cut
    short, or one that is not the release, never leaves a package that later
    reads as complete. A `destination` that appeared meanwhile (another Slicer
    downloading the same release) is used if it is the release, and is never
    touched. Returns the folder to put on sys.path.
    """
    root = os.path.dirname(destination) or "."
    try:
        os.makedirs(root, exist_ok=True)
        staging = tempfile.mkdtemp(dir=root, prefix=".unpacking-")
    except OSError as error:
        raise EngineUnavailable(f"the FlexReg code cannot be stored in {root} ({error}).") from error
    try:
        _unpack(data, os.path.join(staging, "sadt_flexreg"))
        if release is not None:
            problem = package_problem(staging, release)
            if problem:
                raise EngineUnavailable(
                    f"the downloaded FlexReg code is not the pinned release ({problem}). "
                    "It was not used.")
        try:
            os.rename(staging, destination)
        except OSError as error:
            # Another process won the race (ENOTEMPTY, or EEXIST, or Windows'
            # refusal to rename onto a folder): its copy is as good as ours if
            # it is the release.
            if os.path.isdir(destination) and (release is None
                                               or package_problem(destination, release) is None):
                return destination
            raise EngineUnavailable(
                f"the FlexReg code cannot be put in {destination} ({error}).") from error
    finally:
        shutil.rmtree(staging, ignore_errors=True)
    return destination


def _unpack(data, package):
    """The FlexReg package of the archive `data`, written into `package`."""
    try:
        # Decompressed with a ceiling: a few KB of gzip can stand for gigabytes.
        with gzip.GzipFile(fileobj=io.BytesIO(data)) as compressed:
            raw = compressed.read(MAX_UNPACKED + 1)
        if len(raw) > MAX_UNPACKED:
            raise EngineUnavailable("the FlexReg archive unpacks to more than "
                                    f"{MAX_UNPACKED // (1024 * 1024)} MB: refused.")
        found = 0
        total = 0
        with tarfile.open(fileobj=io.BytesIO(raw), mode="r:") as archive:
            for member in archive.getmembers():
                parts = member.name.split("/")
                if len(parts) < 6 or tuple(parts[1:5]) != PACKAGE_PATH:
                    continue
                relative = parts[5:]
                if not member.isfile() or any(p in ("", ".", "..") for p in relative):
                    continue
                total += member.size
                if member.size > MAX_MEMBER or total > MAX_PACKAGE:
                    raise EngineUnavailable(
                        "a file of the FlexReg archive is larger than any the package holds: refused.")
                target = os.path.join(package, *relative)
                if not os.path.realpath(target).startswith(os.path.realpath(package) + os.sep):
                    continue
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with archive.extractfile(member) as source, open(target, "wb") as handle:
                    handle.write(source.read())
                found += 1
    except (tarfile.TarError, gzip.BadGzipFile, EOFError, zlib.error) as error:
        # Mostly a proxy or a captive portal answering with an HTML page.
        raise EngineUnavailable(
            f"what was downloaded for the FlexReg code is not a valid archive ({error}).") from error
    except OSError as error:
        raise EngineUnavailable(f"the FlexReg code could not be written to disk ({error}).") from error
    if not found or not os.path.isfile(os.path.join(package, "__init__.py")):
        raise EngineUnavailable(
            "the SADT-VISOR release archive holds no FlexReg package "
            "(tools/FlexReg/src/sadt_flexreg).")


def plan_source():
    """The cache folder, resolved here: call it on the main thread.

    `slicer.app.cachePath` is Qt state a worker thread must not read. Plain
    string out: `flexreg_source` and `flexreg_engine` use it from any thread.
    """
    try:
        return {"root": cache_root()}
    except Exception as error:  # noqa: BLE001 -- said to the user as one message
        raise EngineUnavailable(f"Slicer's cache folder could not be found ({error}).") from error


def _locate(plan=None, release=None, download=_download):
    """(folder, release) of the code to import; release is None for a developer's checkout."""
    checkout = os.environ.get(SOURCE_VARIABLE, "")
    if checkout:
        folder = os.path.join(checkout, "tools", TOOL, "src")
        if os.path.isfile(os.path.join(folder, "sadt_flexreg", "__init__.py")):
            return folder, None
        raise EngineUnavailable(f"{SOURCE_VARIABLE} holds no FlexReg tool ({checkout}).")

    release = release or pinned_release()
    try:
        root = plan["root"] if isinstance(plan, dict) else (plan or plan_source()["root"])
        folder = os.path.join(root, f"tools-{release.VERSION}")
        if os.path.lexists(folder):
            if package_problem(folder, release) is None:
                return folder, release
            _discard(folder)
    except OSError as error:
        raise EngineUnavailable(f"the FlexReg code cache cannot be read ({error}).") from error

    url = ARCHIVE_URL.format(repo=REPOSITORY, commit=release.COMMIT)
    try:
        data = download(url)
    except EngineUnavailable:
        raise
    except Exception as error:  # noqa: BLE001 -- said to the user as one message
        raise EngineUnavailable(
            f"the FlexReg code could not be downloaded from GitHub ({error}). "
            "This computer needs to reach github.com once.") from error
    return extract_package(data, folder, release), release


def flexreg_source(root=None, release=None, download=_download):
    """The folder holding the FlexReg tool's `sadt_flexreg` package.

    A developer's checkout first (SADT_VISOR_SOURCE/tools/FlexReg/src), then
    the pinned release, downloaded into the cache the first time and checked
    against its manifest every time. A cache that does not match is discarded
    and downloaded once more; if the download does not match either, the
    user is told and nothing is run. `root` is the cache folder, or the plan
    of `plan_source`.
    """
    return _locate(root, release, download)[0]


def _version_key(name):
    return tuple(int(part) for part in re.findall(r"\d+", name))


def prune_cache(root, keep):
    """Remove what earlier versions and crashed runs left in the cache.

    `keep` is the folder of the version in use. Called after a successful
    load only. The cache folder may be shared with Slicer installs pinned to
    other versions, so a `tools-*` folder goes only when it is an OLDER version
    than `keep` and nobody has used it for a month (a load touches the folder
    in use); a newer one is never touched. Staging and discarded folders go
    when they are more than a day old: a younger one may be another Slicer's
    download.
    """
    try:
        names = os.listdir(root)
    except OSError:
        return
    now = time.time()
    current = _version_key(keep)
    for name in names:
        path = os.path.join(root, name)
        if name == keep or not os.path.isdir(path):
            continue
        try:
            age = now - os.path.getmtime(path)
            if name.startswith("tools-"):
                if _version_key(name) < current and age > OLD_VERSION_SECONDS:
                    shutil.rmtree(path, ignore_errors=True)
            elif name.startswith((".unpacking-", ".discarded-")) and age > STALE_SECONDS:
                shutil.rmtree(path, ignore_errors=True)
        except OSError:
            pass


def flexreg_engine(plan=None):
    """`sadt_flexreg`, the FlexReg tool's own code, imported into Slicer.

    The patch, the curve and the registration are numpy and vtk only, about a
    second on an arch: run here they cost no upload of the scan, no tool
    process and no download of the mesh back, which on a remote server is ten
    times the computation. One source still: this is the package the tool
    runs, not a copy of it.

    May download on first use: call it off the main thread, with the `plan`
    that `plan_source` made on the main thread.
    """
    folder, release = _locate(plan)
    if _ENGINE["folder"] == folder and is_current(_ENGINE["module"]):
        return _ENGINE["module"]
    # The pinned release is imported through a finder that hashes each file as
    # it is imported; a developer's checkout is trusted as it always was.
    finder = VerifiedFinder(os.path.join(folder, "sadt_flexreg"), release.FILES) if release else None
    module = import_engine(folder, _ENGINE["folder"], UPDATE_HINT, finder)
    _ENGINE.update(module=module, folder=folder)
    if release is not None:
        try:
            os.utime(folder)  # in use: an old-version prune elsewhere must leave it
        except OSError:
            pass
        prune_cache(os.path.dirname(folder), os.path.basename(folder))
    return module


def engine_loaded():
    """Whether `flexreg_engine` has already imported the code (no download then)."""
    return is_current(_ENGINE["module"])
