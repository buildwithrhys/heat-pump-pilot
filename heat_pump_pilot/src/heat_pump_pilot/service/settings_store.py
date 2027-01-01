"""Runtime preferences, editable from the dashboard without a restart.

Stored as ``settings.json`` in the data directory. The Supervisor configuration
keeps only install-time and safety settings; these four are the ones a person
adjusts while using Heat Pump Pilot. The operating mode can only be set to a
controlling mode when the Supervisor side has enabled control and named a
climate entity, so the dashboard cannot widen what the admin allowed.
"""

from __future__ import annotations

import json
import logging
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from ..config import OperatingMode, Settings

log = logging.getLogger("heat_pump_pilot.settings")

MODE_LINES = {
    "monitor": "Records and prices your energy use, learns your house, changes nothing.",
    "shadow": "As Monitor, plus saves every 24-hour plan so its advice can be scored against what happened.",
    "balanced": "Acts on the plan, moving your setpoint by up to the maximum offset, and your heating curve if allowed.",
    "max_savings": "Acts on the plan, moving your setpoint by up to 1.5 times the offset, capped at 2 °C.",
}

FIELDS: dict[str, dict[str, Any]] = {
    "control_enabled": {"type": "bool", "default": False, "group": "control", "label": "Allow control",
                        "help": "Lets Heat Pump Pilot move your room setpoint and heating curve when the operating mode is Balanced or Max savings. Off takes effect on the next cycle."},
    "control_climate_entity": {"type": "entity", "default": None, "optional": True, "group": "control", "label": "Climate entity",
                               "help": "The heating zone Heat Pump Pilot may adjust. Apart from this it writes only to your heating curve and hot water, if allowed below."},
    "operating_mode": {"type": "enum", "default": "monitor", "choices": ["monitor", "shadow", "balanced", "max_savings"],
                       "labels": {"monitor": "Monitor", "shadow": "Shadow", "balanced": "Balanced", "max_savings": "Max savings"},
                       "lines": MODE_LINES, "group": "control", "label": "Operating mode",
                       "help": "Balanced and Max savings need Allow control on."},
    "manual_rates": {"type": "text", "default": None, "optional": True, "group": "prices", "label": "Your electricity prices", "placeholder": "00:00 7.9, 05:00 26.5",
                     "help": "Only needed if you are not with Octopus, or Heat Pump Pilot cannot read your prices. Write each start time and the price in pence from then on, including VAT: "
                             "00:00 7.9, 05:00 26.5 means 7.9p from midnight and 26.5p from 05:00. One number means the same price all day. "
                             "A change applies from today; days before keep the price they had, except in the first 24 hours, so you can correct a typing mistake. Leave empty to use the Octopus integration."},
    "manual_standing_charge_p_per_day": {"type": "number", "default": None, "min": 0.0, "max": 300.0, "step": 0.01, "unit": "p/day", "optional": True, "group": "prices",
                                         "label": "Electricity standing charge", "help": "Optional. Used only with the prices you enter here. Shown once per day, never added to heating or hot water costs."},
    "comparison_fuel": {"type": "enum", "default": "gas", "choices": ["gas", "oil"], "labels": {"gas": "Gas", "oil": "Oil"},
                        "lines": {"gas": "Compare with a mains gas boiler.", "oil": "Compare with a heating oil (kerosene) boiler."},
                        "group": "comparisons", "label": "Compare the heat pump with", "help": "Which boiler the \"same heat\" comparison uses."},
    "oil_price_p_per_litre": {"type": "number", "default": 88.0, "min": 0.0, "max": 300.0, "step": 0.1, "unit": "p/litre", "group": "comparisons",
                              "label": "Heating oil price", "help": "Used only when comparing with oil. Enter what you paid per litre at your last delivery, including VAT; 88p, about the UK average in January 2027, is only a starting figure. One litre is counted as 10.35 kWh."},
    "gas_tariff": {"type": "enum", "default": "flexible", "choices": ["flexible", "tracker", "fixed", "own"],
                   "labels": {"flexible": "Flexible Octopus", "tracker": "Octopus Tracker", "fixed": "Octopus 12M Fixed", "own": "My own price"},
                   "lines": {"flexible": "Follows Ofgem's price cap, so close to what most homes pay. Pick this if you have no gas supply.",
                             "tracker": "A price that changes daily with the wholesale market.",
                             "fixed": "The one-year fixed deal on sale now, at today's price for every day.",
                             "own": "Type the price from your own gas bill, with any supplier."},
                   "group": "comparisons", "label": "Gas tariff",
                   "help": "The gas price the \"same heat on gas\" comparison uses. Octopus publishes these for your region, and Heat Pump Pilot looks them up each day, standing charge included."},
    "gas_price_p_per_kwh": {"type": "number", "default": 10.96, "min": 0.0, "max": 50.0, "step": 0.01, "unit": "p/kWh", "group": "comparisons",
                            "label": "Gas unit price", "help": "The unit rate on your gas bill, including VAT. Used for every day compared."},
    "boiler_efficiency": {"type": "number", "default": 0.85, "min": 0.5, "max": 1.0, "step": 0.01, "unit": "%", "percent": True, "group": "comparisons",
                          "label": "Boiler efficiency", "help": "How much of the fuel's energy the boiler turns into heat over a year. 85% suits a modern condensing boiler; older ones are nearer 75%."},
    "control_curve": {"type": "bool", "default": True, "group": "control", "label": "Adjust the heating curve",
                      "help": "While Allow control is on, raises your heating curve a little when electricity is cheap and lowers it while the house runs on stored heat, then puts yours back. "
                              "Never more than 0.3 above yours or half as much again, whichever is less, and never to water hotter than 45 °C. Starts once it has learned how your radiators respond. Turn off to change only the thermostat."},
    "control_dhw_entity": {"type": "entity", "default": None, "optional": True, "group": "control", "label": "Hot water entity (optional)",
                           "help": "The water_heater entity for the cylinder. When set, Heat Pump Pilot raises its target during a planned reheat and restores it afterwards."},
    "trial_mode": {"type": "bool", "default": False, "group": "control", "label": "Trial: alternate days",
                   "help": "Alternates whole days between Heat Pump Pilot acting and your ordinary thermostat, so the saving can be measured fairly. Results appear on the Energy costs tab after a couple of weeks."},
    "control_max_offset_c": {"type": "number", "default": 1.0, "min": 0.0, "max": 2.0, "step": 0.5, "unit": "°C", "group": "control",
                             "label": "Maximum setpoint offset", "help": "How far Heat Pump Pilot may move your setpoint either way when control is on. Max savings uses one and a half times this, capped at 2 °C."},
    "design_outdoor_c": {"type": "number", "default": None, "min": -10.0, "max": 5.0, "step": 0.5, "unit": "°C", "optional": True, "group": "comparisons",
                         "label": "Coldest day your heating is sized for", "help": "The outdoor temperature in your heat loss survey, often called the design temperature, for example -3. Your heat loss is shown for a day this cold. Leave empty to use the usual figure for your region."},
    "gas_standing_charge_p_per_day": {"type": "number", "default": None, "min": 0.0, "max": 200.0, "step": 0.01, "unit": "p/day", "optional": True, "group": "comparisons",
                                      "label": "Gas standing charge", "help": "Optional. The daily standing charge you would pay for a gas supply. When set, the \"same heat on gas\" comparison adds it to the gas side for each day compared, because a household heating with gas pays it on top of the gas used. Your electricity standing charge is left out of both sides, because you pay it either way."},
    "survey_heat_loss_kw": {"type": "number", "default": None, "min": 0.5, "max": 40.0, "step": 0.1, "unit": "kW", "optional": True, "group": "comparisons",
                            "label": "Surveyed heat loss", "help": "From your installer's heat loss survey, if you have one. Used as a starting point for the learned figure and shown beside it."},
    "heat_pump_rated_kw": {"type": "number", "default": None, "min": 1.0, "max": 50.0, "step": 0.5, "unit": "kW", "optional": True, "group": "comparisons",
                           "label": "Heat pump rated output", "help": "Nameplate heating output, for example 7 for an aroTHERM plus 7 kW. Used to show the margin over your heat loss."},
    "publish_for_predbat": {"type": "bool", "default": True, "group": "advanced", "label": "Share Heat Pump Pilot's plan with Predbat",
                            "help": "Publishes sensor.heat_pump_pilot_plan in Home Assistant: the heating Heat Pump Pilot plans above what recent days used, in the format Predbat reads as an extra load forecast. "
                                    "Empty while Heat Pump Pilot is not controlling the heating. Predbat uses it only once you add it to load_forecast in Predbat's apps.yaml (see System health)."},
    "use_predbat": {"type": "bool", "default": True, "group": "advanced", "label": "Use Predbat's battery plan",
                    "help": "When Predbat is installed, Heat Pump Pilot reads its battery and solar plan to work out what extra heating would really cost in each half hour: "
                            "solar you would otherwise export, the battery, or the grid. Read only; Heat Pump Pilot never changes anything in Predbat. Has no effect without Predbat."},
}
OPTION_KEYS = ("control_enabled", "control_climate_entity", "control_curve", "control_dhw_entity", "trial_mode", "operating_mode", "control_max_offset_c",
               "manual_rates", "manual_standing_charge_p_per_day", "comparison_fuel", "oil_price_p_per_litre",
               "gas_tariff", "gas_price_p_per_kwh", "gas_standing_charge_p_per_day", "boiler_efficiency", "survey_heat_loss_kw", "heat_pump_rated_kw",
               "design_outdoor_c", "use_predbat", "publish_for_predbat")
# keys that older releases held in the Supervisor options file
MIGRATED_FROM_OPTIONS = ("operating_mode", "gas_price_p_per_kwh", "boiler_efficiency", "control_max_offset_c",
                         "control_enabled", "control_climate_entity")


OLD_DEFAULT_GAS_PRICE = 6.24


class SettingsError(ValueError):
    pass


def validate(key: str, value: Any) -> Any:
    spec = FIELDS.get(key)
    if spec is None:
        raise SettingsError(f"unknown setting {key}")
    if spec["type"] == "enum":
        if value not in spec["choices"]:
            raise SettingsError(f"{key} must be one of {', '.join(spec['choices'])}")
        return value
    if spec["type"] == "bool":
        if isinstance(value, bool):
            return value
        if str(value).lower() in ("true", "1", "yes", "on"):
            return True
        if str(value).lower() in ("false", "0", "no", "off", ""):
            return False
        raise SettingsError(f"{key} must be true or false")
    if spec["type"] == "entity":
        if value in (None, ""):
            return None
        v = str(value).strip()
        if "." not in v or not v.startswith(("climate.", "water_heater.")):
            raise SettingsError(f"{key} must be a climate or water_heater entity id such as climate.living_room")
        if key == "control_climate_entity" and not v.startswith("climate."):
            raise SettingsError("the climate entity must be a climate.* entity")
        if key == "control_dhw_entity" and not v.startswith("water_heater."):
            raise SettingsError("the hot water entity must be a water_heater.* entity")
        return v
    if value in (None, "") and spec.get("optional"):
        return None
    if spec["type"] == "text":
        from ..pricing.manual import parse_schedule

        text = " ".join(str(value).split())
        if not text:
            return None
        try:
            parse_schedule(text)
        except ValueError as exc:
            raise SettingsError(str(exc)) from exc
        return text
    try:
        v = float(value)
    except (TypeError, ValueError) as exc:
        raise SettingsError(f"{key} must be a number") from exc
    if not (spec["min"] <= v <= spec["max"]):
        raise SettingsError(f"{key} must be between {spec['min']} and {spec['max']}")
    return v


@dataclass
class SettingsStore:
    path: Path
    values: dict[str, Any]
    migrated_from_options: bool = False

    @classmethod
    def load(cls, data_dir: Path, options_file: Path | None = None) -> "SettingsStore":
        path = data_dir / "settings.json"
        values = {k: FIELDS[k]["default"] for k in OPTION_KEYS}
        migrated = False
        if path.is_file():
            try:
                doc = json.loads(path.read_text())
                for k in OPTION_KEYS:
                    if k in doc:
                        values[k] = validate(k, doc[k])
                migrated = bool(doc.get("migrated_from_options", False))
                if "gas_tariff" not in doc:  # before 0.10.2 there was only a typed price, 6.24p unless changed
                    if doc.get("gas_price_p_per_kwh") in (None, OLD_DEFAULT_GAS_PRICE):
                        values["gas_price_p_per_kwh"] = FIELDS["gas_price_p_per_kwh"]["default"]
                    else:
                        values["gas_tariff"] = "own"
                if doc.get("survey_outdoor_c") is not None:
                    cls._merge_survey_temperature(values, float(doc["survey_outdoor_c"]))
            except Exception as exc:  # noqa: BLE001
                log.warning("settings.json unreadable (%s); using defaults", exc)
        store = cls(path, values, migrated)
        if not migrated and options_file and options_file.is_file():
            store._migrate(options_file)
        return store

    @staticmethod
    def _merge_survey_temperature(values: dict[str, Any], survey_c: float) -> None:
        """Before 0.10.5 the survey's outdoor temperature was a second box beside the design temperature.

        Now there is one. Where the two differed, the surveyed figure is restated at the design temperature,
        so it still describes the same house.
        """
        from ..model import DESIGN_INDOOR_C

        design_c, kw = values.get("design_outdoor_c"), values.get("survey_heat_loss_kw")
        if design_c is None:
            values["design_outdoor_c"] = validate("design_outdoor_c", survey_c)
        elif kw is not None and design_c != survey_c:
            values["survey_heat_loss_kw"] = validate("survey_heat_loss_kw", round(kw * (DESIGN_INDOOR_C - design_c) / (DESIGN_INDOOR_C - survey_c), 2))

    def _migrate(self, options_file: Path) -> None:
        """Copy values the Supervisor config used to hold, once, then ignore them."""
        try:
            opts = json.loads(options_file.read_text()) or {}
        except Exception:  # noqa: BLE001
            opts = {}
        for k in MIGRATED_FROM_OPTIONS:
            if k in opts and opts[k] not in (None, ""):
                if k == "gas_price_p_per_kwh" and opts[k] == OLD_DEFAULT_GAS_PRICE:
                    continue
                try:
                    self.values[k] = validate(k, opts[k])
                    if k == "gas_price_p_per_kwh":
                        self.values["gas_tariff"] = "own"
                    log.info("migrated add-on option %s=%r into settings.json", k, opts[k])
                except SettingsError as exc:
                    log.warning("could not migrate add-on option %s=%r: %s", k, opts[k], exc)
        self.migrated_from_options = True
        self.save()

    def save(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self.path.write_text(json.dumps({**self.values, "migrated_from_options": self.migrated_from_options}, indent=2))

    def apply(self, settings: Settings) -> None:
        """Push the stored values onto the live Settings object the platform uses."""
        settings.control_enabled = bool(self.values.get("control_enabled", False))
        settings.control_climate_entity = self.values.get("control_climate_entity")
        settings.control_dhw_entity = self.values.get("control_dhw_entity")
        settings.control_curve = bool(self.values.get("control_curve", True))
        settings.trial_mode = bool(self.values.get("trial_mode", False))
        settings.operating_mode = OperatingMode(self.values["operating_mode"])
        settings.gas_tariff = str(self.values.get("gas_tariff") or "flexible")
        settings.gas_price_p_per_kwh = float(self.values["gas_price_p_per_kwh"])
        settings.boiler_efficiency = float(self.values["boiler_efficiency"])
        settings.gas_standing_charge_p_per_day = self.values.get("gas_standing_charge_p_per_day")
        settings.comparison_fuel = str(self.values.get("comparison_fuel") or "gas")
        settings.oil_price_p_per_litre = float(self.values.get("oil_price_p_per_litre", 88.0))
        settings.manual_rates = self.values.get("manual_rates")
        settings.manual_standing_charge_p_per_day = self.values.get("manual_standing_charge_p_per_day")
        settings.control_max_offset_c = float(self.values["control_max_offset_c"])
        settings.design_outdoor_c = self.values.get("design_outdoor_c")
        settings.survey_heat_loss_kw = self.values.get("survey_heat_loss_kw")
        settings.heat_pump_rated_kw = self.values.get("heat_pump_rated_kw")
        settings.use_predbat = bool(self.values.get("use_predbat", True))
        settings.publish_for_predbat = bool(self.values.get("publish_for_predbat", True))

    def update(self, changes: dict[str, Any], settings: Settings) -> dict[str, Any]:
        new = dict(self.values)
        for k, v in changes.items():
            new[k] = validate(k, v)
        possible = bool(new.get("control_enabled")) and bool(new.get("control_climate_entity"))
        if "operating_mode" in changes and new["operating_mode"] in ("balanced", "max_savings") and not possible:
            raise SettingsError("Switch Allow control on and choose a climate entity before a controlling mode")
        self.values = new
        self.save()
        self.apply(settings)
        return dict(self.values)

    def reset(self, key: str | None, settings: Settings) -> dict[str, Any]:
        keys = [key] if key else list(OPTION_KEYS)
        for k in keys:
            if k not in FIELDS:
                raise SettingsError(f"unknown setting {k}")
            self.values[k] = FIELDS[k]["default"]
        self.save()
        self.apply(settings)
        return dict(self.values)

    def describe(self, settings: Settings) -> dict[str, Any]:
        return {"values": dict(self.values), "fields": FIELDS, "gate": control_gate(settings),
                "effective": {"operating_mode": settings.operating_mode.value, "control_enabled": settings.control_enabled,
                              "climate_entity": settings.control_climate_entity}}


def control_gate(settings: Settings) -> dict[str, Any]:
    possible = bool(settings.control_enabled and settings.control_climate_entity)
    return {"allow_control": bool(settings.control_enabled), "climate_entity": settings.control_climate_entity, "control_possible": possible,
            "message": None if possible else ("Needs Allow control on" if not settings.control_enabled else "Choose a climate entity")}
