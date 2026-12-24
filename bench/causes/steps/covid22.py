"""Cases 8 and 9: the "etl" step of cowidev.jhu, without download, upload, chat and the big file.

The packages for these left out steps are not installed. Importing one of them gives an empty
stand-in, and the log lists them all, to show that nothing of pandas or the project is missing.
"""

import importlib.abc
import importlib.machinery
import logging
import sys
from unittest import mock

stand_ins = []


class StandIn(importlib.abc.MetaPathFinder, importlib.abc.Loader):
    def __init__(self, only=None):
        self.only = only

    def find_spec(self, name, path=None, target=None):
        if self.only and not name.startswith(self.only):
            return None
        stand_ins.append(name)
        return importlib.machinery.ModuleSpec(name, self, is_package=True)

    def create_module(self, spec):
        module = mock.MagicMock(name=spec.name)
        module.__path__ = []
        module.__spec__ = spec
        return module

    def exec_module(self, module):
        pass


import pandas  # noqa: E402  (its optional packages must stay missing)

sys.meta_path.insert(0, StandIn("cowidev.utils.params"))  # settings and passwords of the left out steps
sys.meta_path.append(StandIn())
jhu = importlib.import_module("cowidev.jhu.__main__")
sys.meta_path.pop()
assert not any(name.startswith(("cowidev.jhu", "cowidev.megafile")) for name in stand_ins), stand_ins
print("stand-ins:", ", ".join(stand_ins))

log = logging.getLogger("jhu")
if hasattr(jhu, "_load_merged"):  # case 8
    data = jhu._load_merged()
    assert jhu.check_data_correctness(data)
    assert jhu.export(data)
else:  # case 9
    data = jhu.load_data()
    jhu.check_data_correctness(data, log)
    jhu.export(data, log)
print(len(data), "rows of input")
