# Automation Examples

Ready-to-adapt automations for common setups. Paste one into a new automation in YAML
mode, then change the entities marked below to match your system.

<!-- toc -->

## Contents

- [Before you start](#before-you-start)
- [React to what the system does](#react-to-what-the-system-does)
- [Control the inverter and battery](#control-the-inverter-and-battery)

<!-- tocstop -->

## Before you start

- The examples use the entity IDs of a fresh install, starting with
  `ecoflow_powerocean_`. If you renamed the device or added a second inverter, check
  the IDs under Settings → Devices & services.
- Placeholders to replace: `switch.your_device` for the device you switch,
  `sensor.electricity_price` for your price sensor (for example from Tibber or Nord
  Pool), and `notify.mobile_app_your_phone` for your notify service.
- The reacting examples only read values and work with **Modbus Control** off. The
  controlling examples need it on.
- Run one controller at a time. The controlling examples all set the Battery Mode, so
  pick the one that fits rather than running them side by side.

## React to what the system does

### Run a device on surplus solar

Switches on a device, such as a heater, a pool pump or a wallbox, while there is solar
to spare. It doesn't wait for export: the battery takes the surplus first, so Grid
Power stays near 0 W until the battery is full. Instead it looks at solar minus house
load, which is the surplus whether it goes to the battery or to the grid.

- **On** once the surplus has been above the device's power plus a margin for five
  minutes. Set `2300` to your device's power plus about 300 W.
- **Off** once the surplus has been below −200 W for three minutes. House load includes
  the device once it runs, so this means it is now drawing from the battery or grid.
- The battery charge condition decides who gets the surplus first. With `90`, the
  battery fills up before the device starts. Remove the condition to run the device
  first and let the battery charge with what is left.

```yaml
alias: Run device on surplus solar
triggers:
  - trigger: template
    value_template: >-
      {{ states('sensor.ecoflow_powerocean_solar_power') | float(0)
         - states('sensor.ecoflow_powerocean_house_power') | float(0) > 2300 }}
    for:
      minutes: 5
    id: surplus
  - trigger: template
    value_template: >-
      {{ states('sensor.ecoflow_powerocean_solar_power') | float(0)
         - states('sensor.ecoflow_powerocean_house_power') | float(0) < -200 }}
    for:
      minutes: 3
    id: shortfall
actions:
  - choose:
      - conditions:
          - condition: trigger
            id: surplus
          - condition: numeric_state
            entity_id: sensor.ecoflow_powerocean_battery_soc
            above: 90
        sequence:
          - action: switch.turn_on
            target:
              entity_id: switch.your_device
      - conditions:
          - condition: trigger
            id: shortfall
        sequence:
          - action: switch.turn_off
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

### Charge from the grid while power is cheap

Charges the battery from the grid at 3 kW up to 80 % while the price is below
0.15 €/kWh. The command is resent every five minutes with a 15-minute expiry. When the
price goes up, it is simply not sent again and the battery returns to Automatic on its
own. The same happens if Home Assistant restarts or the price sensor stops updating.

```yaml
alias: Charge battery while power is cheap
triggers:
  - trigger: time_pattern
    minutes: /5
  - trigger: state
    entity_id: sensor.electricity_price
conditions:
  - condition: numeric_state
    entity_id: sensor.electricity_price
    below: 0.15
actions:
  - action: ef_powerocean_tcpmodbus.set_battery_command
    data:
      device_id: "{{ device_id('select.ecoflow_powerocean_battery_mode') }}"
      mode: charge_battery
      power: 3000
      charge_limit_soc: 80
      expire_in: 900
mode: single
```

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

### Keep the battery full for the evening

Once the battery reaches 90 % during the day, it is held until 17:00. Surplus solar is
exported as usual, but a cloudy spell or a big load at midday no longer drains it, so
the charge is still there for the evening peak. The hold expires at 17:00 by itself.

```yaml
alias: Keep the battery full for the evening
triggers:
  - trigger: numeric_state
    entity_id: sensor.ecoflow_powerocean_battery_soc
    above: 90
conditions:
  - condition: time
    after: "10:00:00"
    before: "16:55:00"
actions:
  - action: ef_powerocean_tcpmodbus.set_battery_command
    data:
      device_id: "{{ device_id('select.ecoflow_powerocean_battery_mode') }}"
      mode: hold_battery
      expire_in: "{{ (today_at('17:00') - now()).total_seconds() | int }}"
mode: single
```
