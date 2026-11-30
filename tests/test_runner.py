"""Check the full test runner's configuration selection."""

import os
import runpy
import unittest
from unittest.mock import patch


class TestFullSuite(unittest.TestCase):
    def test_default_and_retry_clear_sample_app(self):
        runner = runpy.run_path("runtests")
        with patch.dict(os.environ, {"SAMPLE_APP": "1"}):
            with patch("subprocess.run") as run:
                run.return_value.returncode = 1
                runner["run_full_suite"]()
            calls = run.call_args_list
            self.assertEqual(calls[1].kwargs["env"]["SAMPLE_APP"], "1")
            for call in (calls[2], calls[3]):
                self.assertFalse(call.kwargs.get("env", os.environ).get("SAMPLE_APP"))
