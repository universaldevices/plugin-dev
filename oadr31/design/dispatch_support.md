# Dispatch Support (DRAFT)

Status: draft, started 2026-12-15. Phase 1 implemented, not yet tested on a device.

## Goal

Support the `DISPATCH_SETPOINT` event payload from the VTN, in two phases:

1. **Phase 1:** process `DISPATCH_SETPOINT` and present it in the UI only. No effect on devices.
2. **Phase 2:** use it for optimization.

Definition, taken from `oadr3_reg_event_types['DISPATCH_SETPOINT']` in `oadr30/definitions.py`:

> The absolute amount of consumption by a resource. Payload value is a float and is indicated by units in
> associated eventPayloadDescriptor. Note: This is used to dispatch resources.

In practice the unit is usually kW, but it is always defined by the event's `payloadDescriptors`.

## Current state

- `Oadr3ControllerNode.shortPoll` fetches events from the VTN and hands the time series to `EventScheduler`.
- The payload types named in `ValuesMap.getNormalizedValuesMap` (`oadr30/values_map.py:31`) are `PRICE`, `GHG` and `EXPORT_PRICE`.
  Multi-value payloads of these types are split into one segment per value.
  Every other type is passed through as a single segment, with no splitting.
- `Oadr3ControllerNode.scheduler_callback` (`Oadr3ControllerNode.py:694`) routes each segment by `segment.getPayloadType()`.
  It acts on `PRICE`, `GHG` and `SIMPLE`. It has no branch for `EXPORT_PRICE`.
- `DISPATCH_SETPOINT` falls through with no action and no log line in BOTH mode.
  In PRICE and SIMPLE mode it logs "Event mode is set for X but we got a payload of type Y" and returns (lines 735-747).
- `ValuesMap` already parses `DISPATCH_SETPOINT` as a float and fills `segment.units` from the matching payload descriptor
  (`values_map.py:105`), so the controller receives the value and its unit.
- Optimizers see only a 4-value `GridState` (NORMAL, MODERATE, HIGH, DR; `opt_config/ven_settings.py:11-15`).
  They get no power value and no event data.
  `BaseOptimizer.optimize` returns early when the grid state is unchanged (`base_optimizer.py:61`).
- No optimizer, device or VEN driver reads power (W/kW). Event targets are not mapped to devices:
  every enabled thermostat, dimmer and switch is targeted.
- Segment end is handled only for `SIMPLE` (`Oadr3ControllerNode.py:716-723`).

## Phase 1: show DISPATCH_SETPOINT in the UI

Scope: the value appears on the `oadr3ven` node. No change to `GridState`, `CGS` or any optimizer.

Requirements:

1. **Branch placement.** Handle `DISPATCH_SETPOINT` in `scheduler_callback` before the `event_mode` checks, as `GHG` is handled
   (`Oadr3ControllerNode.py:731`).
   It is then shown whatever the `event_mode` (PRICE, SIMPLE or BOTH), and logs no mode-mismatch warning.
2. **Units.** Normalize the value to kW using `segment.units` (W, kW, MW).
   If the unit is missing or unknown, ignore the event and log a warning.
3. **Display.** Add a driver on `oadr3ven` for the value, with its `profile.json` entry (and the editor and NLS entries it needs),
   following the `GHG` pattern:
   - driver definition (`Oadr3EnergyOptimizerNode.py:7-14`)
   - update / get / query methods (`Oadr3EnergyOptimizerNode.py:41-45`, `163-167`)
   - `profile.json:56`
4. **Segment end.** When a dispatch segment ends, the driver shows n/a (or similar).
   The segment-end branch handles only `SIMPLE` today, so it needs a dispatch case.
   To verify: how to express n/a for a numeric driver. `udi_interface`'s `setDriver` sends `str(value)`
   (`.venv/lib/python3.12/site-packages/udi_interface/node.py:116`), so `None` would arrive as the string "None".
5. **Stale value.** The display is cleared by `clear_stale_dispatch` (`Oadr3ControllerNode.py`), called from `shortPoll`
   in both branches. If a dispatch value is shown and no `DISPATCH_SETPOINT` segment in the current time series covers "now"
   (no events, or a replaced series), the driver is reset to n/a once.

Implemented as: driver `DSP` (UOM 30, kW) with the `dispatch` editor in `profile.json`; `updateDispatch` / `getDispatch` /
`queryDispatch` in `Oadr3EnergyOptimizerNode.py`; `dispatch_to_kw`, `show_dispatch`, `clear_dispatch` and `clear_stale_dispatch`
in `Oadr3ControllerNode.py`.

UOM 30 is confirmed as Kilowatts in `nucore/uom.py`. `nucore`'s unit converter (`value_resolution.py`) handles only temperature and time,
so `dispatch_to_kw` stays.

Still to verify on a device:
- n/a: the driver is set to `None`, which `udi_interface` sends as the string "None".

## Phase 2: use DISPATCH_SETPOINT for optimization (open design)

Not decided yet. The constraints from the current code:

- **No power data.** A real limit needs a power source first: an IoX power driver, a user-entered rating per device, or an estimate.
- **Alternative: reuse the DR grid state.** Map a dispatch value onto the existing grid-state model.
  It is coarse, but it needs no power data and the optimizers already react to it.
- **Separate path.** Because `optimize` skips when the grid state is unchanged, a dispatch limit that doesn't change `CGS`
  needs its own entry point beside the grid-state path.
- **Coordination.**
  - User-override detection compares the device value with `last_applied_*` (`base_optimizer.py:143`). Commands sent by a dispatch limit
    must set those, or they will look like a user override and trigger opt-out.
  - The switch optimizer runs a duty-cycle task (`switch_optimizer.py:107-189`).
  - Restore on segment end must reuse or extend `_revert_to_initial_settings` (`base_optimizer.py:84`).
- **Targets.** Target-to-device mapping doesn't exist today.
- **Semantics.** Is the value a ceiling or a level? The library says "absolute amount of consumption".
  Your definition says maximum power within an interval. This needs confirming before enforcement is designed.
- **Precedence.** Does dispatch override price-based decisions? Proposal: yes.
- **Reporting.** Do we report back (`DEMAND`, `OPERATING_STATE`) so the VTN can verify compliance?

No method names are decided for Phase 2.

## Out of scope (for now)

- `DISPATCH_SETPOINT_RELATIVE` and `CONTROL_SETPOINT`.
- `CHARGE_STATE_SETPOINT`.
- Regulation services (`REGULATION_SETPOINT`, up/down regulation).
- Capacity reservation and subscription payloads.
- CTA-2045 and alert payloads.
