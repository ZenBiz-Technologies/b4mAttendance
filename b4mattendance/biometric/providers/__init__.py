"""Central attendance applications ERPNext can pull punches from and push staff to."""

from .base import CentralProvider, ProviderConfig, ProviderError
from .generic import GenericRestProvider
from .salarybox import SalaryBoxProvider

PROVIDERS = {
	"SalaryBox": SalaryBoxProvider,
	"Generic REST": GenericRestProvider,
}


def get_provider(config: ProviderConfig) -> CentralProvider:
	try:
		return PROVIDERS[config.provider](config)
	except KeyError:
		raise ProviderError(f"Unknown central attendance provider: {config.provider!r}")
