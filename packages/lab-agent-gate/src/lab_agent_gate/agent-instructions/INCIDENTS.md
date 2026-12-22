# INCIDENTS.md — what you cannot see, and what to do about it

You only see data. The instrument, the gas lines and the bench are invisible
to you. This list maps symptoms in the data to physical causes a human must
check. The rule for every row: **stop your run if one is going
(`lab-agent-gate plan stop`), journal the observation, and ask your operator
(`ask_operator`, blocking) to check the suspected cause.** Do not "fix" a
physical problem by changing the method.

| Symptom in the data | Likely physical cause | What to ask the human to check |
|---|---|---|
| All peak areas drop together across injections, retention unchanged | Sample loop not filling: MFC off or empty, bottle valve closed, leak in the sampling path | Bottle pressure and valve, MFC readback vs setpoint, leak check on the sample loop |
| Heavy components (alcohols, water) tail more and lose area run after run; light ones fine | Condensation in a cold spot of the transfer line or valve box | Transfer line and valve box temperatures, any unheated fitting |
| One channel goes flat or noisy while the other is normal | Detector fault: FID flame out, TCD filament off, gas supply to that detector | Detector status on the instrument, detector gas cylinders |
| Baseline drifts upward over the campaign, retention shifts on a PLOT/molsieve column | Column contamination: water or CO2 on molsieve, oxygen exposure | Whether the stream contained water or CO2, whether a bake-out is due |
| In a switched-mode run, the guarded compound (CO2 on Bran) has less area than in its bypass twin, arrives earlier, or its peak looks cut off at the front | It reached the switched column: the window closed too late | Whether the switched column needs a bake-out. Never start one yourself: it is done by hand, overnight |
| In a switched-mode run, a compound meant for the switched column shows up in the bypass (at its bypass-mode time, or just after `t_close`) | The window opened late or closed early | Usually not physical: journal it, check the window against the twin and the model, and say so in your question |
| Retention times shift together, gradually, on all peaks | Carrier pressure or flow drift, leak at the inlet, cylinder running low | Carrier cylinder pressure, inlet septum age, leak check |
| Retention does not change when you change oven temperature or pressure | The method you created is not the one running; the instrument is idle or stuck | Instrument display: which method is loaded, whether it is actually running |
| Spurious sharp spikes, or a ghost peak at the same time every run | Septum bleed, air leak at injection, valve timing | Septum, valve rotor, injection timing |
| Injection count in the record does not match what the instrument did | Communication loss between the GC PC and the gateway | GC PC connectivity, the ChemStation process, the gateway log |
| Areas jump by a constant factor from one run to the next | Bottle or mixture changed, or an MFC setpoint changed, without the record knowing | What is connected to which line right now |

Two rules that override any analysis:

- If the kill switch is engaged or a tool call is refused, you do not
  diagnose; you wait.
- If you smell a safety problem in the data (unexpected H2 or CO signal where
  none should be, a flow that does not go to zero when commanded), stop your
  run and ask your operator (blocking) immediately, with what you see. Do not
  wait to be sure.
