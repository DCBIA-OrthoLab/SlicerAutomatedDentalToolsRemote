"""Importing `sadt_flexreg` from bytes that were checked at the moment they are used.

Hashing a folder and then importing from it leaves gaps: a `.pyc` in
`__pycache__` that matches a file's mtime and size is executed without the
source being read, a folder that cannot be listed is skipped, and the package
imports submodules lazily, inside functions, long after the check. So this
finder serves `sadt_flexreg` and `sadt_flexreg.*` itself: for each import it
finds the file in the package folder, reads its bytes, compares their sha256
to the manifest right then, and compiles those very bytes. It never reads or
writes bytecode, and the folder is never put on `sys.path`, so nothing else
in it can shadow or be imported.
"""

import hashlib
import importlib.abc
import importlib.util
import os

PACKAGE = "sadt_flexreg"


class VerifiedLoader(importlib.abc.Loader):
    def __init__(self, path, digest):
        self.path, self.digest = path, digest

    def create_module(self, spec):
        return None

    def exec_module(self, module):
        if os.path.islink(self.path):
            raise ImportError(f"{module.__name__}: a link is not served")
        with open(self.path, "rb") as handle:
            data = handle.read()
        if hashlib.sha256(data).hexdigest() != self.digest:
            raise ImportError(f"{module.__name__} is not the pinned release's file: refused")
        # dont_inherit: nothing of this module's own __future__ flags leaks in.
        code = compile(data, self.path, "exec", dont_inherit=True)
        # Executed only after the bytes matched the pinned manifest, above.
        exec(code, module.__dict__)  # nosec B102


class VerifiedFinder(importlib.abc.MetaPathFinder):
    """Serves `sadt_flexreg` from `package`, only the files of `files` {relative path: sha256}."""

    sadt_flexreg_finder = True

    def __init__(self, package, files):
        self.package = package
        self.files = dict(files)

    def find_spec(self, fullname, path=None, target=None):
        if fullname != PACKAGE and not fullname.startswith(PACKAGE + "."):
            return None
        parts = fullname.split(".")[1:]
        candidates = [(parts + ["__init__.py"], True)]
        if parts:
            candidates.append((parts[:-1] + [parts[-1] + ".py"], False))
        for relative, is_package in candidates:
            name = "/".join(relative)
            if name in self.files:
                location = os.path.join(self.package, *relative)
                spec = importlib.util.spec_from_file_location(
                    fullname, location, loader=VerifiedLoader(location, self.files[name]),
                    submodule_search_locations=[os.path.dirname(location)] if is_package else None)
                spec.cached = None
                return spec
        # Not in the manifest: not part of the release, so not importable. Other
        # finders are not asked either for the package's own names.
        raise ModuleNotFoundError(f"No module named {fullname!r} in the pinned FlexReg release",
                                  name=fullname)
