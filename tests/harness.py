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

__all__ = ["MockConfigEntry", "async_capture_events"]
