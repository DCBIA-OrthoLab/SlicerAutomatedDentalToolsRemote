"""Where the FlexReg tool's code comes from, and importing it into Slicer.

The panel runs the patch, the curve and the registration in Slicer with the
FlexReg tool's own package, `sadt_flexreg`: numpy and vtk, about a second on
an arch, and the same on every OS. Only `flexreg_source` differs between the
two extensions; `flexreg_engine` and everything that calls it are the same.

Here (Automated Dental Tools Remote), there is no tools folder on this
computer: the tools run on a server. The code comes from the SADT-VISOR
release this extension is pinned to, downloaded once from GitHub (the
FlexReg package only, a few hundred KB) into Slicer's cache. A developer's
checkout (SADT_VISOR_SOURCE) takes precedence, as it does in the other
extension.
"""

import io
import os
import tarfile
import tempfile
import urllib.request

TOOL = "FlexReg"

# The SADT-VISOR tools release whose FlexReg code this panel runs. It needs a
# FlexReg without torch, with `patch_index`, the `Curve` mode and `also_move`:
# an older release is refused by flexreg_engine with a message saying so.
TOOLS_VERSION = "2026.12.02-1"

REPOSITORY = "DCBIA-OrthoLab/SADT-VISOR"
ARCHIVE_URL = "https://codeload.github.com/{repo}/tar.gz/refs/tags/tools-{version}"
SOURCE_VARIABLE = "SADT_VISOR_SOURCE"

# Inside the release archive: <top>/tools/FlexReg/src/sadt_flexreg/...
PACKAGE_PATH = ("tools", TOOL, "src", "sadt_flexreg")


class EngineUnavailable(RuntimeError):
    """The FlexReg tool's code cannot be imported into this Slicer."""


_ENGINE = {"module": None, "folder": None}


def cache_root():
    """Slicer's cache folder, where the downloaded code is kept."""
    import slicer

    return os.path.join(slicer.app.cachePath, "FlexRegRemote")


def _download(url, timeout=60.0):
    if not url.startswith("https://"):
        raise EngineUnavailable(f"Refusing to download FlexReg from {url}: only https is used.")
    request = urllib.request.Request(url, headers={"User-Agent": "sadt-slicer-client"})
    # Called only with ARCHIVE_URL, a fixed https URL, and https is checked above.
    with urllib.request.urlopen(request, timeout=timeout) as response:  # nosec B310
        return response.read()


def extract_package(data, destination):
    """Unpack `sadt_flexreg` out of a release archive into `destination/sadt_flexreg`.

    Only regular files under <top>/tools/FlexReg/src/sadt_flexreg are taken,
    and every name is checked to stay inside that folder: an archive is data
    from the network, and a member named `../x` or a link must not write
    anywhere else. Unpacked beside its final place and renamed into it, so a
    download cut short never leaves a half package that later reads as
    complete. Returns the folder to put on sys.path.
    """
    os.makedirs(os.path.dirname(destination) or ".", exist_ok=True)
    staging = tempfile.mkdtemp(dir=os.path.dirname(destination) or ".", prefix=".unpacking-")
    package = os.path.join(staging, "sadt_flexreg")
    found = 0
    with tarfile.open(fileobj=io.BytesIO(data), mode="r:gz") as archive:
        for member in archive.getmembers():
            parts = member.name.split("/")
            if len(parts) < 6 or tuple(parts[1:5]) != PACKAGE_PATH:
                continue
            relative = parts[5:]
            if not member.isfile() or any(p in ("", ".", "..") for p in relative):
                continue
            target = os.path.join(package, *relative)
            if not os.path.realpath(target).startswith(os.path.realpath(package) + os.sep):
                continue
            os.makedirs(os.path.dirname(target), exist_ok=True)
            with archive.extractfile(member) as source, open(target, "wb") as handle:
                handle.write(source.read())
            found += 1
    if not found or not os.path.isfile(os.path.join(package, "__init__.py")):
        import shutil

        shutil.rmtree(staging, ignore_errors=True)
        raise EngineUnavailable(
            "the SADT-VISOR release archive holds no FlexReg package "
            "(tools/FlexReg/src/sadt_flexreg).")
    if os.path.isdir(destination):
        import shutil

        shutil.rmtree(destination, ignore_errors=True)
    os.replace(staging, destination)
    return destination


def flexreg_source(root=None, version=TOOLS_VERSION, download=_download):
    """The folder holding the FlexReg tool's `sadt_flexreg` package.

    A developer's checkout first (SADT_VISOR_SOURCE/tools/FlexReg/src), then
    the pinned release, downloaded into the cache the first time.
    """
    checkout = os.environ.get(SOURCE_VARIABLE, "")
    if checkout:
        folder = os.path.join(checkout, "tools", TOOL, "src")
        if os.path.isfile(os.path.join(folder, "sadt_flexreg", "__init__.py")):
            return folder
        raise EngineUnavailable(f"{SOURCE_VARIABLE} holds no FlexReg tool ({checkout}).")

    folder = os.path.join(root or cache_root(), f"tools-{version}")
    if os.path.isfile(os.path.join(folder, "sadt_flexreg", "__init__.py")):
        return folder
    url = ARCHIVE_URL.format(repo=REPOSITORY, version=version)
    try:
        data = download(url)
    except Exception as error:  # noqa: BLE001 -- said to the user as one message
        raise EngineUnavailable(
            f"the FlexReg code could not be downloaded from GitHub ({error}). "
            "This computer needs to reach github.com once.") from error
    extract_package(data, folder)
    return folder


def flexreg_engine():
    """`sadt_flexreg`, the FlexReg tool's own code, imported into Slicer.

    The patch, the curve and the registration are numpy and vtk only, about a
    second on an arch: run here they cost no upload of the scan, no tool
    process and no download of the mesh back, which on a remote server is ten
    times the computation. One source still: this is the package the tool
    runs, not a copy of it.
    """
    import importlib
    import sys

    folder = flexreg_source()
    if _ENGINE["module"] is not None and _ENGINE["folder"] == folder:
        return _ENGINE["module"]
    # Another source (the tools moved to a new release): forget the old one.
    for name in [n for n in sys.modules if n == "sadt_flexreg" or n.startswith("sadt_flexreg.")]:
        del sys.modules[name]
    sys.path.insert(0, folder)
    try:
        module = importlib.import_module("sadt_flexreg")
    except ImportError as error:
        raise EngineUnavailable(
            f"the FlexReg code of these tools cannot run in Slicer ({error}). "
            "It needs a tools release where FlexReg no longer uses torch: "
            "update the tools from the SADT Tools Manager.") from error
    finally:
        sys.path.remove(folder)
    import inspect

    if "patch_index" not in inspect.signature(module.run).parameters:
        raise EngineUnavailable(
            "the FlexReg code of these tools predates this panel (no patch index, "
            "no drawn curve). Update the tools from the SADT Tools Manager.")
    _ENGINE.update(module=module, folder=folder)
    return module
