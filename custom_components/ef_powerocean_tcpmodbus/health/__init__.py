"""How the integration watches its own health and tells the user about it.

What to use for a problem, with examples in CONTRIBUTING.md under "Reporting a
Problem":

- A value is missing: return None, never 0.
- A value is wrong or stuck: a check in powerocean/reading_checks.py. announcer.py
  tells the user.
- The user has to decide or fix something: a class in repair_offers.py.
- The inverter does not answer: nothing. The Modbus client raises, and outage.py
  tells the user.
"""
