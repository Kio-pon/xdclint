"""Check Vivado XDC pin constraints against the top-level HDL module."""

from .checks import RULES, Finding, Report, check
from .hdl import TopError

__version__ = "0.1.0"
__all__ = ["RULES", "Finding", "Report", "TopError", "__version__", "check"]
