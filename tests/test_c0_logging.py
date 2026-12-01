"""Offline regression tests for explicit C0 trace logging."""
import importlib.util
import logging
from pathlib import Path
import unittest
from unittest.mock import patch

path = Path(__file__).resolve().parents[1] / "custom_components/midea_cloud_control/c0_diagnostics.py"
spec = importlib.util.spec_from_file_location("c0_logging_test", path)
module = importlib.util.module_from_spec(spec)
spec.loader.exec_module(module)
_TRACE_LOGGER, log_c0 = module._TRACE_LOGGER, module.log_c0


class TestLogging(unittest.TestCase):
    def setUp(self):
        self.old = _TRACE_LOGGER.level
        self.addCleanup(_TRACE_LOGGER.setLevel, self.old)
        self.payload = bytes([0xc0] + [0]*18)

    def test_inherited_debug_does_not_log(self):
        _TRACE_LOGGER.setLevel(logging.NOTSET)
        with patch.object(_TRACE_LOGGER, 'debug') as debug:
            log_c0(self.payload)
            debug.assert_not_called()

    def test_explicit_debug_logs_only_payload(self):
        _TRACE_LOGGER.setLevel(logging.DEBUG)
        with patch.object(_TRACE_LOGGER, 'debug') as debug:
            log_c0(self.payload)
            debug.assert_called_once_with('C0_RESEARCH payload=%s', self.payload.hex())

    def test_invalid_payload_not_logged(self):
        _TRACE_LOGGER.setLevel(logging.DEBUG)
        with patch.object(_TRACE_LOGGER, 'debug') as debug:
            log_c0(None)
            log_c0(bytes([0xc1] + [0]*18))
            debug.assert_not_called()
