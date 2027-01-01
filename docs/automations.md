[Documentation](README.md) / Automation Examples

# Automation Examples

Example automations for common setups. Paste one into a new automation in YAML mode,
then change the entities marked below to match your system.

For your own automations, the
[Set battery command](battery-control.md#commanding-the-battery-from-automations)
action is convenient: it sets the Battery Mode, its power and the Battery Charge Limit
in one step, and can return to Automatic on its own after a set time.

<!-- toc -->

## Contents

- [Before you start](#before-you-start)
- [React to what the system does](#react-to-what-the-system-does)
- [Control the inverter and battery](#control-the-inverter-and-battery)
- [Events](#events)

<!-- tocstop -->

## Before you start

- The examples use the entity IDs of a fresh install in English, starting with
  `ecoflow_powerocean_`. In another language, with a renamed device or with a second
  inverter, the IDs differ, so use your own.
- The first two controlling examples work as they are. The others need values from
  elsewhere, such as an electricity price.
- Placeholders to replace: `switch.your_device` for the device you switch,
  `sensor.electricity_price` for your price sensor (for example from Tibber or Nord
  Pool), `sensor.energy_production_today` for your solar forecast (the name Forecast.Solar
  uses), and `notify.mobile_app_your_phone` for your notify service.
- The reacting examples only read values and work with **Modbus Control** off. The
  controlling examples need it on.
- Run one controller at a time. Most controlling examples set the Battery Mode, so
  pick the one that fits rather than running them side by side. Only the one for negative
  prices can run next to another, as it switches Grid Feed-in.

## React to what the system does

### Run a device on surplus solar

Switches on a device, such as a heater, a pool pump or a wallbox, while there is solar
to spare. It doesn't wait for export: the battery takes the surplus first, so Grid
Power stays near 0 W until the battery is full. Instead it follows **Solar Surplus**,
solar minus house load, which is the surplus whether it goes to the battery or to the
grid.

The quickest way is the blueprint. It asks for one or more devices, their combined
power and how full the battery should be first:

[![Open your Home Assistant instance and show the blueprint import dialog with a specific blueprint pre-filled.](https://my.home-assistant.io/badges/blueprint_import.svg)](https://my.home-assistant.io/redirect/blueprint_import/?blueprint_url=https%3A%2F%2Fgithub.com%2FMaxGrmm%2FEF-PowerOcean-TcpModbus%2Fblob%2Fmain%2Fblueprints%2Fautomation%2Fef_powerocean_tcpmodbus%2Fsurplus_device.yaml)

The blueprint switches the devices on and off together. It also switches them off when
the surplus ends in the evening, even if you turned them on yourself.

To build it yourself instead, a template binary sensor decides when there is a surplus,
and a short automation follows it. Add the sensor to `configuration.yaml`:

```yaml
template:
  - binary_sensor:
      - name: Solar surplus
        unique_id: solar_surplus
        delay_on:
          minutes: 5
        delay_off:
          minutes: 3
        state: >-
          {% set surplus = states('sensor.ecoflow_powerocean_solar_surplus') | float(0) %}
          {% if this.state == 'on' %}
            {{ surplus > -200 }}
          {% else %}
            {{ surplus > 2300
               and states('sensor.ecoflow_powerocean_battery_soc') | float(0) >= 90 }}
          {% endif %}
```

- **On** once the surplus has been above `2300` W for five minutes. Set it to your
  device's power plus about 300 W.
- **Off** once the surplus has been below −200 W for three minutes. House load includes
  the device once it runs, so this means it is now drawing from the battery or grid.
- `90` lets the battery fill up before the device starts. Set it to `0` to run the
  device first and let the battery charge with what is left.

```yaml
alias: Run device on surplus solar
triggers:
  - trigger: state
    entity_id: binary_sensor.solar_surplus
    to: ["on", "off"]
actions:
  - action: switch.turn_{{ trigger.to_state.state }}
    target:
      entity_id: switch.your_device
mode: single
```

### Get alerts for grid outages and faults

Sends a notification when the grid goes down and comes back, and when the inverter
reports a fault. The fault message includes the active fault codes.

```yaml
alias: PowerOcean outage and fault alerts
triggers:
  - trigger: state
    entity_id: sensor.ecoflow_powerocean_grid_mode
    to: islanded
    id: outage
  - trigger: state
    entity_id: sensor.ecoflow_powerocean_grid_mode
    from: islanded
    to: grid
    id: restored
  - trigger: state
    entity_id: binary_sensor.ecoflow_powerocean_system_fault
    to: "on"
    for:
      minutes: 1
    id: fault
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: outage
        sequence:
          - action: notify.mobile_app_your_phone
            data:
              title: Grid outage
              message: >-
                The PowerOcean is running off-grid. Battery at
                {{ states('sensor.ecoflow_powerocean_battery_soc') }} %.
      - conditions:
          - condition: trigger
            id: restored
        sequence:
          - action: notify.mobile_app_your_phone
            data:
              title: Grid restored
              message: The PowerOcean is connected to the grid again.
      - conditions:
          - condition: trigger
            id: fault
        sequence:
          - action: notify.mobile_app_your_phone
            data:
              title: PowerOcean fault
              message: >-
                The inverter reports a fault. Active codes:
                {{ states('sensor.ecoflow_powerocean_active_fault_codes') }}
mode: queued
```

## Control the inverter and battery

### Hold the battery at night

Keeps the charge in the battery from 22:00 to 06:00, while the grid supplies the house.
After 8 hours (28800 seconds), the mode returns to Automatic by itself. Because it has an
end, the hold also continues after a restart of Home Assistant.

```yaml
alias: Hold the battery at night
triggers:
  - trigger: time
    at: "22:00:00"
actions:
  - action: ef_powerocean_tcpmodbus.set_battery_command
    data:
      entity_id: select.ecoflow_powerocean_battery_mode
      mode: hold_battery
      expire_in: 28800
mode: single
```

### Charge the battery at fixed hours

Charges the battery at 3 kW from 01:00 to 05:00, for example with a cheaper night tariff.
The grid supplies what the solar power does not. Set the time, the power and the
duration (14400 seconds are 4 hours) to match your tariff.

```yaml
alias: Charge the battery at night
triggers:
  - trigger: time
    at: "01:00:00"
actions:
  - action: ef_powerocean_tcpmodbus.set_battery_command
    data:
      entity_id: select.ecoflow_powerocean_battery_mode
      mode: charge_battery
      power: 3000
      expire_in: 14400
mode: single
```

To keep room for solar, set the **Battery Charge Limit** to less than 100 %.

### Charge from the grid while power is cheap

Charges the battery from the grid at 3 kW up to 80 % while the price is below
0.15 €/kWh, and leaves the rest of the battery for solar. Once the price goes up, the
battery returns to Automatic and the **Battery Charge Limit** to 100 %.

```yaml
alias: Charge battery while power is cheap
triggers:
  - trigger: time_pattern
    minutes: /5
  - trigger: state
    entity_id: sensor.electricity_price
actions:
  - if:
      - condition: numeric_state
        entity_id: sensor.electricity_price
        below: 0.15
    then:
      - action: ef_powerocean_tcpmodbus.set_battery_command
        data:
          entity_id: select.ecoflow_powerocean_battery_mode
          mode: charge_battery
          power: 3000
          charge_limit_soc: 80
          expire_in: 900
    else:
      - condition: numeric_state
        entity_id: number.ecoflow_powerocean_battery_charge_limit
        below: 100
      - action: ef_powerocean_tcpmodbus.set_battery_command
        data:
          entity_id: select.ecoflow_powerocean_battery_mode
          mode: automatic
          charge_limit_soc: 100
mode: single
```

- The limit has to be set back, because it stays when a mode ends. If you always use a
  limit of your own, such as 90 %, put it in place of both 100s.
- The command is sent again every five minutes and ends by itself after 15. If the
  automation stops running, the battery does not keep charging.

### Stop exporting at negative prices

When the price drops below zero, exporting costs money. This turns off **Grid Feed-in**
while the price is negative, so surplus solar goes into the battery and the inverter
curtails the rest once it is full. Feed-in is turned back on when the price recovers.

```yaml
alias: Stop exporting at negative prices
triggers:
  - trigger: numeric_state
    entity_id: sensor.electricity_price
    below: 0
    id: negative
  - trigger: numeric_state
    entity_id: sensor.electricity_price
    above: 0
    id: positive
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: negative
        sequence:
          - action: switch.turn_off
            target:
              entity_id: switch.ecoflow_powerocean_grid_feed_in
      - conditions:
          - condition: trigger
            id: positive
        sequence:
          - action: switch.turn_on
            target:
              entity_id: switch.ecoflow_powerocean_grid_feed_in
mode: single
```

### Keep the battery free for the midday peak

With a limit on your grid export, a battery that is full before noon cannot take the
midday peak, and that solar is lost. On a sunny day, this exports the morning surplus
up to your **Solar Export Limit** and stores only what is above it. At 14:00 the mode
returns to Automatic by itself, and the afternoon sun fills the battery.

It also helps if your export price is better in the morning. Without either, Automatic
does just as well.

```yaml
alias: Keep the battery free for the midday peak
triggers:
  - trigger: time
    at: "07:00:00"
conditions:
  - condition: numeric_state
    entity_id: sensor.energy_production_today
    above: 40
actions:
  - action: ef_powerocean_tcpmodbus.set_battery_command
    data:
      entity_id: select.ecoflow_powerocean_battery_mode
      mode: export_solar_first
      expire_in: "{{ (today_at('14:00') - now()).total_seconds() | int }}"
mode: single
```

- The forecast is in kWh. Set the 40 to what your system makes on a sunny day.
- If the battery is often not full by the evening, use an earlier time than 14:00.

## Events

The integration fires these events. Each one is also offered as a device trigger: in
the automation editor, choose **Device**, pick the inverter and then the event, with
no event type to type in. Every event carries the inverter's `device_id`.

| Device trigger             | Event type                                      | When                                                      | Data                                                         |
| -------------------------- | ----------------------------------------------- | --------------------------------------------------------- | ------------------------------------------------------------ |
| Battery command expired    | `ef_powerocean_tcpmodbus_command_expired`       | A command's `expire_in` ran out and the mode is Automatic | `mode` that expired, `entity_id` of the Battery Mode         |
| Control test started       | `ef_powerocean_tcpmodbus_control_test_started`  | A mode of the control test began                          | `power`, `mode`                                              |
| Control test finished      | `ef_powerocean_tcpmodbus_control_test_finished` | A mode of the control test ended or was aborted           | `mode`, `outcome`, `abort_reason`, `verdicts`, `report_file` |
| Reading check failed       | `ef_powerocean_tcpmodbus_reading_check_failed`  | Readings look wrong and control steps aside               | `status`, `check`                                            |
| Reading check passed again | `ef_powerocean_tcpmodbus_reading_check_cleared` | The readings look right again                             | `status`, `check`                                            |
| Firmware changed           | `ef_powerocean_tcpmodbus_firmware_changed`      | The inverter reports a new firmware version               | `from`, `to`                                                 |

After a firmware change, run the
[control test](control-test.md) to see
whether control still works.
