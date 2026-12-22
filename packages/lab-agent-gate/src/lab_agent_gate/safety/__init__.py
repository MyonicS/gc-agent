"""The code that decides whether the instrument may act.

The kill switch, the guard that applies it, and the audit log that records
every decision. Everything here refuses by default; this is the code a
safety review reads first. Setpoint limits are the devices' own (ADR-0013).
"""
