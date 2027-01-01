"""Sends the control manager's commands to the inverter, and keeps what was sent.

It knows how the inverter wants to be told: the control word and the setpoints, the
order they go out in and when a battery power switch may follow or must be lifted.
What to command is the control manager's decision.
"""

from __future__ import annotations

import logging
from collections.abc import Callable
from datetime import datetime
from typing import NamedTuple, Protocol

from homeassistant.exceptions import HomeAssistantError
from homeassistant.util import dt

from .const import DOMAIN
from .heartbeat import Heartbeat
from .modbus import ModbusClient
from .powerocean.const import (
    CONTROL_COMMAND_BATTERY_SAVER_BIT,
    CONTROL_COMMAND_METHOD_MASK,
    CONTROL_COMMAND_METHOD_SHIFT,
    CONTROL_COMMAND_REGISTER,
    CONTROL_COMMAND_SWITCH_MASK,
    CONTROL_COMMAND_SWITCH_SHIFT,
    CONTROL_COMMAND_UNSAFE_BITS,
    CONTROL_FEATURES,
    SWITCH_AFTER_METHOD_S,
    SWITCH_HOLD,
)
from .powerocean.models import (
    BatterySwitch,
    ControlFeature,
    ControlFeatureDef,
    InverterModel,
)
from .powerocean.registers import RegisterDef, RegisterType, encode_register
from .powerocean.util import seconds_since

_LOGGER = logging.getLogger(__name__)


class RequireAuthority(Protocol):
    """Raises unless the inverter is following us, for the write that comes next."""

    async def __call__(self) -> None: ...


class Command(NamedTuple):
    """One thing to tell the inverter."""

    feature: ControlFeature = ControlFeature.AUTOMATIC
    power: float = 0.0
    # The battery power switch sent alongside, where the model has one.
    switch: BatterySwitch = BatterySwitch.ALLOW


class CommandSender:
    """Writes the setpoints and the control word."""

    def __init__(
        self,
        modbus_client: ModbusClient,
        heartbeat: Heartbeat,
        *,
        registers_by_key: dict[str, RegisterDef],
        inverter_model: InverterModel,
        native_hold: bool,
        is_enabled: Callable[[], bool],
        require_authority: RequireAuthority,
    ) -> None:
        self._modbus_client = modbus_client
        self._heartbeat = heartbeat
        self._registers_by_key = registers_by_key
        self._inverter_model = inverter_model
        # Whether holding the battery is the battery power switch's job (bits 8-9
        # of 40534) rather than a +1 W battery setpoint's.
        self.native_hold = native_hold
        self._is_enabled = is_enabled
        self._require_authority = require_authority

        self._commanded = Command()
        # A restart within the inverter's control window leaves it still following the
        # method it was last told, so the first poll re-asserts rather than assuming
        # control lapsed. Nothing is written at all while Modbus Control is off.
        self._stale = is_enabled()
        self.battery_saver = False
        # A switch to lift at the next poll: one that failed to lift, or one that may
        # be left from before a restart, which the inverter keeps even under the app.
        # Only Modbus Control sets one, so without it there is nothing to lift.
        self.release_pending = native_hold and is_enabled()
        # Whether that switch is one the control test left. It is then lifted under a
        # heartbeat even with Modbus Control off, which the test runs without.
        self.release_with_heartbeat = False
        # The last control word written, so an unchanged one is not sent again.
        self._written_word: int | None = None
        self._last_write_time: datetime | None = None
        # When the method bits last changed in a written word; a switch waits
        # SWITCH_AFTER_METHOD_S after it, sent by a later poll.
        self._method_changed_at: datetime | None = None

    @property
    def commanded(self) -> Command:
        """Return the last command the inverter was told."""
        return self._commanded

    @property
    def commanded_definition(self) -> ControlFeatureDef:
        """Return what the last command sends on this model."""
        return self._definition(self._commanded.feature)

    @property
    def word(self) -> int:
        """Return the control word that the commanded state composes to."""
        return self._compose(self._commanded.feature, self._commanded.switch)

    @property
    def written_switch(self) -> BatterySwitch:
        """Return the battery power switch last written, which a wait can delay."""
        return _switch_of(self._written_word)

    @property
    def switch_unsent(self) -> bool:
        """Return whether the commanded switch still waits to be written."""
        return (
            self._commanded.switch is not BatterySwitch.ALLOW
            and self.written_switch is not self._commanded.switch
        )

    @property
    def switch_may_be_set(self) -> bool:
        """Return whether the inverter may hold a switch that has to be lifted."""
        return self._commanded.switch is not BatterySwitch.ALLOW or self.release_pending

    @property
    def stale(self) -> bool:
        """Return whether the inverter may have lost the last command."""
        return self._stale

    def mark_stale(self) -> None:
        """Send the command again at the next apply, even if it has not changed."""
        self._stale = True

    def written_within(self, seconds: float) -> bool:
        """Return whether the last command went out less than *seconds* ago."""
        if self._last_write_time is None:
            return False
        return seconds_since(self._last_write_time, dt.now()) < seconds

    def differs(self, command: Command) -> bool:
        """Return whether *command* is another than the last one, to the watt."""
        return command._replace(power=round(command.power)) != (
            self._commanded._replace(power=round(self._commanded.power))
        )

    def reset(self) -> None:
        """Forget the last command, once control has been given up."""
        self._commanded = Command()
        self._stale = False

    async def async_apply(self, command: Command) -> Command:
        """Send *command* unless the inverter has it, and return the one it replaces."""
        if self.differs(command) or self._stale:
            await self._async_send(command)
        elif self.switch_unsent:
            await self._async_send_waiting_switch()
        # Committed only once the inverter has been told: recording a command the
        # write never delivered would look settled and never be retried.
        replaced, self._commanded = self._commanded, command
        return replaced

    async def async_rewrite_word(self) -> None:
        """Write the control word again, for a changed battery saver bit."""
        word = self.word
        self._require_connection()
        # Battery saver applies on its own, like the LED brightness does. Only a
        # control method or switch needs the app locked out, so only they take
        # control.
        if (
            self.commanded_definition.commands_power
            or self._commanded.switch is not BatterySwitch.ALLOW
        ):
            await self._require_authority()

        await self._async_write_word(word)
        self._note_written()

    async def async_release_switch(self) -> None:
        """Let the battery move both ways again, on the default method.

        The inverter keeps a switch after the heartbeat lapses, even under the app,
        so it is never left to the lapse. With Modbus Control on it is lifted under
        a heartbeat: on a PowerOcean Plus a lift written without one let the battery
        charge again but not discharge. Giving up control lifts it before the
        heartbeat stops. Control is never taken only to lift: a lift left over with
        Modbus Control off, after a failed one, goes out without a heartbeat, except
        for a switch the control test left. A lift that fails is tried again at every
        poll until one succeeds.
        """
        if not self.switch_may_be_set:
            return
        word = self._default_word()
        failure: object = "not connected"
        if self._modbus_client.reachable:
            failure = "the heartbeat was refused"
            try:
                needs_heartbeat = self._is_enabled() or self.release_with_heartbeat
                if not needs_heartbeat or await self._heartbeat.async_ensure_fresh():
                    await self._async_write_word(word)
                    failure = None
            except HomeAssistantError as err:
                failure = err
            if failure is None:
                self._commanded = self._commanded._replace(switch=BatterySwitch.ALLOW)
                # The inverter is on the default method now, whatever was commanded.
                if self._is_enabled():
                    self.mark_stale()
                return
        if not self.release_pending:
            _LOGGER.warning(
                "Could not release the battery power switch (0x%08X), "
                "trying again at the next poll: %s",
                word,
                failure,
            )
        self.release_pending = True

    def _definition(self, feature: ControlFeature) -> ControlFeatureDef:
        """Return what *feature* sends on this model."""
        if self.native_hold and feature is ControlFeature.HOLD_BATTERY:
            return SWITCH_HOLD
        return CONTROL_FEATURES[feature]

    def _compose(self, feature: ControlFeature, switch: BatterySwitch) -> int:
        """Build the control word (40534) for *feature* and *switch*."""
        method = self._definition(feature).method.command_value
        word = (method & CONTROL_COMMAND_METHOD_MASK) << CONTROL_COMMAND_METHOD_SHIFT
        if self.battery_saver:
            word |= 1 << CONTROL_COMMAND_BATTERY_SAVER_BIT
        word |= (switch & CONTROL_COMMAND_SWITCH_MASK) << CONTROL_COMMAND_SWITCH_SHIFT
        return word

    def _default_word(self) -> int:
        """Return the control word for the default method with no switch."""
        return self._compose(ControlFeature.AUTOMATIC, BatterySwitch.ALLOW)

    def _require_connection(self) -> None:
        if not self._modbus_client.reachable:
            raise HomeAssistantError(
                translation_domain=DOMAIN, translation_key="not_connected"
            )

    async def _async_send(self, command: Command) -> None:
        """Send *command* as a few control words in order.

        A setpoint goes out before its method, so the method never acts on a stale
        one, and is released only once the method no longer acts on it. Measured on
        a PowerOcean Plus, a battery power switch is ignored in the same word as a new
        method, so it follows in a word of its own; it outlives the heartbeat, and
        lifting it under a battery setpoint overshot 5 kW, so it is lifted on the
        default method, which a switch hold runs. A word the inverter already has
        is not sent again, unless control went stale.
        """
        self._require_connection()

        feature, power, switch = command
        definition = self._definition(feature)
        if definition.commands_power or switch is not BatterySwitch.ALLOW:
            await self._require_authority()
        if (
            self._commanded.switch is not BatterySwitch.ALLOW
            and switch is not self._commanded.switch
        ):
            await self._async_write_new_word(self._default_word())

        method_word = self._compose(feature, BatterySwitch.ALLOW)
        if definition.commands_power:
            await self._async_write_setpoint(feature, power)
            await self._async_write_new_word(method_word)
        else:
            await self._async_write_new_word(method_word)
            await self._async_clear_setpoint(self._commanded.feature)
        # Right after a method change the switch would be ignored; a later poll
        # sends it.
        if switch is not BatterySwitch.ALLOW and self._switch_may_follow():
            await self._async_write_new_word(self._compose(feature, switch))
        self._note_written()

    def _switch_may_follow(self) -> bool:
        """Return whether the method has run long enough to take a switch."""
        if self._method_changed_at is None:
            return True
        return seconds_since(self._method_changed_at, dt.now()) >= SWITCH_AFTER_METHOD_S

    async def _async_send_waiting_switch(self) -> None:
        """Send the switch a method change held back, once the method has settled."""
        if not self._switch_may_follow():
            return
        await self._require_authority()
        await self._async_write_new_word(self.word)
        self._note_written()

    async def _async_clear_setpoint(self, feature: ControlFeature) -> None:
        """Release the limit feature left in its register.

        Selecting the default method does not undo a setpoint the inverter still
        holds, and zero is the value that means no limit to it.
        """
        if not self._definition(feature).commands_power:
            return
        await self._require_authority()
        await self._async_write_setpoint(feature, 0.0)

    async def _async_write_setpoint(
        self, feature: ControlFeature, watts: float
    ) -> None:
        """Write the register the feature's method acts on, with the feature's sign."""
        definition = CONTROL_FEATURES[feature]
        if definition.setpoint_key is None:
            return
        try:
            register = self._registers_by_key[definition.setpoint_key]
        except KeyError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="setpoint_not_mapped",
                translation_placeholders={
                    "setpoint": definition.setpoint_key,
                    "model": str(self._inverter_model),
                },
            ) from err
        value = round(watts) * definition.sign

        try:
            words = encode_register(value, RegisterType.INT32)
        except ValueError as err:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="value_out_of_range",
                translation_placeholders={
                    "value": str(value),
                    "what": definition.setpoint_key,
                },
            ) from err

        await self._modbus_client.async_write(
            register.address, words, what=f"setpoint {value} W"
        )

    async def _async_write_new_word(self, value: int) -> None:
        """Write a control word, unless the inverter already has it."""
        if value != self._written_word or self._stale:
            await self._async_write_word(value)

    async def _async_write_word(self, value: int) -> None:
        """Write a control word, refusing one that reaches an unsafe bit."""
        if value & CONTROL_COMMAND_UNSAFE_BITS:
            raise HomeAssistantError(
                translation_domain=DOMAIN,
                translation_key="unsafe_control_command",
                translation_placeholders={"value": f"0x{value:08X}"},
            )
        await self._modbus_client.async_write(
            CONTROL_COMMAND_REGISTER,
            encode_register(value, RegisterType.UINT32),
            what=f"control command 0x{value:08X}",
        )
        if self._written_word is not None and _method_of(value) != _method_of(
            self._written_word
        ):
            self._method_changed_at = dt.now()
        self._written_word = value
        # Whatever switch the inverter had, it now has the one written.
        self.release_pending = self.release_with_heartbeat = False

    def _note_written(self) -> None:
        """Record a command as delivered, so polling neither repeats nor drops it."""
        self._last_write_time = dt.now()
        self._stale = False


def _method_of(word: int) -> int:
    return (word >> CONTROL_COMMAND_METHOD_SHIFT) & CONTROL_COMMAND_METHOD_MASK


def _switch_of(word: int | None) -> BatterySwitch:
    if word is None:
        return BatterySwitch.ALLOW
    return BatterySwitch(
        (word >> CONTROL_COMMAND_SWITCH_SHIFT) & CONTROL_COMMAND_SWITCH_MASK
    )
