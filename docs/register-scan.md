[Documentation](README.md) / Register Scan

# Register Scan

Run this to help add support for a model that is not tested yet. It reads the values of
your inverter and does not write to it.

1. Open the [Run register scan](https://my.home-assistant.io/redirect/tools_perform_action/?service=ef_powerocean_tcpmodbus.run_register_scan) action in Home Assistant and select **Perform action**. Name the inverter only if you have more than one.

   <img width="520" alt="The Run register scan action" src="images/run-register-scan.jpg" />

   <details>
   <summary>The same action in YAML</summary>

   ```yaml
   action: ef_powerocean_tcpmodbus.run_register_scan
   ```

   </details>

2. Wait for the notification. The scan takes 1 to 2 minutes.
3. On the device page, select **Download diagnostics**.
4. [Open an issue](https://github.com/MaxGrmm/EF-PowerOcean-TcpModbus/issues/new/choose) and attach the file.

Modbus Control can stay on during the scan. The scan does not start during a control test. The report stays available until Home Assistant restarts.

<details>
<summary>What it reads</summary>

- All registers that the integration knows for your model
- The registers from EcoFlow's newer point table that the integration does not poll yet
- The address ranges near them

With a computer at hand, [scripts/register_scan.py](../CONTRIBUTING.md#register-scan) can also
sample repeatedly and watch the values change.

</details>
