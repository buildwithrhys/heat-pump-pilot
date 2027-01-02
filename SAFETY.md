# Safety and control boundaries

Control of heating equipment is treated as safety-sensitive. These rules bind the code, not just the documentation.

## Current state: read-only

Phases 0 to 4 contain no code path that writes to equipment. Specifically: the Home Assistant client has no generic `call_service`; the only service it invokes is `weather.get_forecasts`, which returns data. The API's `/api/control/*` routes return HTTP 403 unconditionally. `HEAT_PUMP_PILOT_CONTROL_ENABLED` exists so that the guard can be tested, but nothing reads it to perform an action. The capability discovery lists writable Vaillant entities so that the Phase 5 design is grounded in reality; listing is not using.

## Pre-conditions for any active control (Phase 5)

Active control requires all of the following, checked at every action: the operating mode is `balanced` or `max_savings`; `HEAT_PUMP_PILOT_CONTROL_ENABLED=true`; the control adapter's `ownership_verified()` is true, which means EnergyPLUS and any EEBUS energy manager are disabled or a documented arbitration exists (the pilot reports `energy_manager_state` and `external_energy_management_activation`, which will be monitored); the target entity is in the documented capability list; fresh measurements exist (indoor temperature and heat pump state younger than 30 minutes, or unchanged while its integration is still reporting); and the user has not engaged the manual override.

## What may be controlled, and what may not

Permitted targets once Phase 5 is authorised: zone room setpoint within the user's comfort band (via quick veto with a bounded duration or a time programme change), DHW setpoint within 40 to 60 degC and DHW boost, and nothing else without a further review. From 0.12.0 also the heating curve, within the limits in "Heating curve under control" below. Never automatically: minimum flow setpoint and outdoor cut-off (changed only on an explicit, confirmed request from the person, see "Heating curve settings" below). Never at all: system off, away mode, legionella settings, backup heater settings, or any manufacturer protection. The compressor and flow temperature are not directly controllable on this installation and Heat Pump Pilot will not emulate that by rapid setpoint changes.

## Comfort and equipment protection

User-defined comfort band enforced on every proposed slot. Minimum compressor runtime and off time, and a cap on setpoint changes per hour, to avoid cycling. Hot water hygiene: never suppress the legionella cycle; never let the cylinder sit below the user's minimum. Respect manufacturer limits reported by the controller (min and max setpoints).

## Fail-safe behaviour

If telemetry is stale, a control call fails, the optimiser stops responding, or the provider reports an error, Heat Pump Pilot withdraws any active override (ends the quick veto) and leaves the manufacturer controls in charge. Manual override is immediate and persists until the user clears it. All proposed, blocked, executed, failed and reverted actions are appended to `control_execution_log` with reasons.

## Conflict prevention

Only one automation may own heating setpoints. While EnergyPLUS retains control, Heat Pump Pilot remains in monitor or shadow mode. Predbat controls the battery, not the heat pump, and the EV is managed by Intelligent Octopus; Heat Pump Pilot reads those systems and never writes to them. From 0.5.0 Heat Pump Pilot reads Predbat's published plan entities (grid, battery, state of charge, rates) to price heating; it calls no Predbat service and changes no Predbat setting. From 0.6.0 Heat Pump Pilot also publishes one sensor of its own, `sensor.heat_pump_pilot_plan`, through `HAControlAdapter.publish_state`, which refuses any entity not named `sensor.heat_pump_pilot_*`. The sensor is information only: Predbat reads it only if the person adds it to Predbat's `load_forecast`, and it carries extra load only while Heat Pump Pilot is actually controlling the heating.

## Credentials

Tokens and API keys are read from environment variables, held as `SecretStr`, never logged and never written to the database.


## Controlled live optimisation (from 0.2.0)

Control is implemented and off by default. It becomes possible only when three add-on options are set together: `control_enabled`, an operating mode of `balanced` or `max_savings`, and `control_climate_entity`. The add-on entry point forces control off if any of the three is missing.

The only write path is `heat_pump_pilot.integrations.homeassistant.control.HAControlAdapter.set_target`, which calls `climate.set_temperature` on that one entity. It is imported solely by `heat_pump_pilot.control.Controller`, which on every cycle checks, in order: configuration, a readable current target, no manual change since the last command (otherwise release and back off for `control_override_hours`), a model-based plan, building model confidence of at least 50%, heat storage learned from this house rather than a typical value, an indoor reading under 30 minutes old (or, for up to six hours, an unchanged one whose integration has sent another reading in the last 30 minutes, because Home Assistant gives a steady value no new time), and, when the plan is to heat less, an indoor temperature not already below the comfort band. Any failure while holding an offset restores the occupant's own setpoint. From 0.11.0 the hot water cylinder, when the person has chosen its entity, does not wait for the house model: raising its target during the cheapest hour and restoring it afterwards needs only prices. It still needs control switched on, no manual change in force and no baseline trial day. Changes are limited to `control_max_offset_c` (max 2 °C), at most one per 25 minutes. Every proposal, write, failure and release is appended to `control_execution_log`. The API has no endpoint that enables control. 

## Heating curve under control (from 0.12.0)

While control is on and acting, the Controller may also set the heating curve number entity, through `HAControlAdapter.set_number`. `control_curve` (Settings tab, "Adjust the heating curve") is on by default but does nothing unless Allow control is on.

- **Limits.** `controller.curve_limits` allows at most 0.3 above the home's own curve or 1.5 times it, whichever is less, and at least 0.7 times it, all inside the entity's own min and max. The Controller applies them again to every value, whatever the plan asks for. The planner also never raises the curve where it predicts water above 45 °C (`MAX_FLOW_C`). The manufacturer's own maximum flow setting still applies on top.
- **Only on evidence.** It needs about 12 hours of steady heating that agree on how the radiators respond, one identifiable heating circuit, and every guard that the room target needs. At most one change per 25 minutes, apart from putting the home's own value back.
- **The home's own value is never only in memory.** It is written to `control_hold.json` (written beside, flushed, then swapped in) before the first change. It is restored when the plan returns to normal, any guard fails, control or the curve setting is switched off, a trial day begins, or the add-on stops. After a crash or power cut it is restored, or carried on from, on the first cycle. A failed restore is tried again every cycle. The room target is saved the same way.
- **People come first.** A curve that matches nothing Heat Pump Pilot set is a change by hand: it stands, becomes the home's own, and control backs off for `control_override_hours`.
- **Remaining risk.** If the add-on is killed and never starts again while the curve is raised, the curve stays raised, within the limits above, until a person changes it. The manufacturer's thermostat and protections still apply.

Every change is logged with action `curve.auto.set` or `curve.auto.end`.

## Endpoints that write

The only endpoints that write to equipment are the two heating curve endpoints below, and each write needs a person to press Change or Undo and confirm.

## Services that return data

The client may call `weather.get_forecasts` and, only when a person presses the button for it, `mypyllant.export` (past energy, from 0.11.0). Both return data and change nothing. `HAClient.service_response` refuses any other service.

## Heating curve settings (from 0.4.0)

The heating curve check on the Overview suggests values for three Vaillant settings: heating curve, minimum flow temperature and heat demand limit (outdoor cut-off). A person can apply a suggestion from the page. This is a one-off write the person asks for, the same as changing the setting in the myVAILLANT app, and is not part of automatic control:

- It is triggered only by `POST /api/heating-curve/apply` or `/undo`, which the dashboard calls only after a confirmation dialog naming the entity, the current value and the new value. Nothing in the optimiser, controller or collection loop calls them. The Controller changes the heating curve only through its own limited path above, and never the other two.
- The write goes through `HAControlAdapter.set_number` in `control.py`, which calls `number.set_value` and refuses any entity outside the `number` domain. Only entities matching the three settings are offered.
- Each value is rounded to the entity's own step and must lie within the entity's own min and max. One request may move the heating curve by at most 0.5, minimum flow by at most 10 °C and the cut-off by at most 6 °C.
- Every change and undo is appended to `control_execution_log` (action `number.set_value`) with the previous value, and the page offers Undo back to that value.
- It does not depend on the Allow control toggle, because it is a single change the person asks for and confirms, not Heat Pump Pilot acting on its own.
