"""Test helpers from whichever Home Assistant test harness is installed.

Home Assistant publishes pytest-homeassistant from 2026.11 on. Older releases
have only pytest-homeassistant-custom-component, which stopped at 2026.10.
"""

try:
    from pytest_homeassistant.common import MockConfigEntry, async_capture_events
except ImportError:
    from pytest_homeassistant_custom_component.common import (
        MockConfigEntry,
        async_capture_events,
    )

from typing import Any

from custom_components.ef_powerocean_tcpmodbus.powerocean.models import (
    InverterModel,
    ModelTraits,
)

__all__ = ["MockConfigEntry", "async_capture_events", "emulated_traits"]


def emulated_traits(model: InverterModel, **choices: Any) -> ModelTraits:
    """Return the model's traits with the Battery Reserve and Hold emulated.

    The control tests assume both unless they choose otherwise in *choices*.
    """
    return model.traits.with_options(
        {"battery_reserve": "emulated", "battery_hold": "emulated", **choices}
    )
