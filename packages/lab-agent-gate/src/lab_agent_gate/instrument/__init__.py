"""Everything that touches the GC, the MFCs or their data.

``runner`` (the guarded path every plan goes through) and ``runs`` (its
records), ``gc`` and ``devices`` (the hardware a run builds), ``plan_configs``
(what the agent writes), ``methods`` (method creation) and ``inspect``
(read-only views of Tiled). The plans themselves are ``lab_agent_gate.plans``.
"""
