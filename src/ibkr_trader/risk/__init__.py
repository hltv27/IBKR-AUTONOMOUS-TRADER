"""Risk: independent risk engine, position-size and exposure limits, kill switch.

Dependency rule: `risk` imports only from `core`. It never imports strategies,
intelligence, execution or broker code, so no signal source can influence how
limits are evaluated.
"""
