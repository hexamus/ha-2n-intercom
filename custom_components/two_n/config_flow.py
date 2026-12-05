"""Config flow for the 2N integration.

Placeholder: the user, reauth, reconfigure and options steps are implemented
in delivery lot L2 (see docs/CAHIER_DES_CHARGES.md, section 5.1).
"""

from __future__ import annotations

from homeassistant.config_entries import ConfigFlow

from .const import DOMAIN


class TwoNConfigFlow(ConfigFlow, domain=DOMAIN):
    """Handle a config flow for 2N devices."""

    VERSION = 1
