"""Contract-driven checks for CSV datasets."""

from .contract import Contract, ContractError
from .validator import Report, validate_csv

__all__ = ["Contract", "ContractError", "Report", "validate_csv"]
__version__ = "0.1.0"
