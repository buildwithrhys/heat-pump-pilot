# Changelog

## 0.12.1

- **Fixed: your thermostat could be left at the wrong temperature.** If Home Assistant took a few minutes to show a change Heat Pump Pilot had made, it mistook the old reading for someone changing the thermostat by hand, stood back, and left its own raised or lowered target in place. The same could happen to the hot water target. **If you use control, check that your thermostat and hot water are set where you want them after updating.**
- **Fixed: control stopped when the room temperature held steady.** Home Assistant gives an unchanged reading no new time, so a room that stayed at 20.2 °C for half an hour looked like a broken sensor and Heat Pump Pilot stood back. It now checks whether the heat pump integration is still sending other readings. If everything from it stops for 30 minutes, control still stands back.
- **Fixed: the hot water target went up and down all night.** After finishing a reheat it planned another, so the target could change every hour and heat water you did not need. It now reheats once for the morning, and again only if the cylinder drops 8 °C below its target.
- **Your hot water target survives a restart or power cut** in the middle of a reheat, and if putting it back fails, it tries again.

## 0.12.0

- **It can now adjust your heating curve.** Raising the thermostat does little if the radiators are already as warm as the curve allows. Heat Pump Pilot now raises the curve a little when electricity is cheap and lowers it while the house runs on stored heat. **If you have already allowed control, this starts by itself** once it has learned how your radiators respond, about 12 hours of steady heating. To change only the thermostat, turn off "Adjust the heating curve" on the Settings tab. If you have not allowed control, nothing is changed.
- **Limits.** Never more than 0.3 above your own curve, or half as much again, whichever is less, and never to water hotter than 45 °C. Your own curve is saved first and put back when a cheap spell ends, when a reading goes missing, when you change something yourself, when the add-on stops, and after a power cut once Heat Pump Pilot is running again.
- **Working the heat pump harder is no longer treated as free.** Hotter water makes a heat pump less efficient. The plan now counts that, so on a flat tariff, or when a battery covers the day, it usually leaves your heating running steadily.
- **Honest savings.** The saving is now worked out at the same average room temperature. Before, part of it came from letting the house run cooler. Expect a smaller figure than you saw before. The plan also never lets the house get more than half a degree cooler than it would be if left alone.
- **Better plans for houses that hold heat well.** Small temperature changes were being rounded away, which hid useful savings.
- **The heating curve check can use your history.** "Get my past energy from Vaillant" now also fetches the last two weeks hour by hour, so the curve can often be checked, and adjusted, straight away. If you used the button before, it is offered once more.
- **The oil or gas comparison includes your heating, or says it cannot.** When Vaillant's own figures were slightly out, heating was quietly dropped and only hot water was compared, which made a boiler look far too cheap. Small differences now use the lower heat figure and are marked as a cautious estimate. Larger ones show a dash and the reason.
- **It says how up to date the heat pump figures are,** and warns when Vaillant has stopped sending them.
- **Agile Octopus is compared automatically,** along with the other tariffs, at the prices Octopus published for your region. It used to need a tick box that was easy to miss.
- **Plainer wording** for the heat loss range and on the System health page.
- **Your thermostat setting survives a power cut too.** If the power went while the target was raised or lowered, that could be mistaken for your own setting.

## 0.11.0

- **Learn your house on day one (Vaillant).** Vaillant keeps a record of the heat your heat pump has delivered. Press "Get my past energy from Vaillant" on the Overview and Heat Pump Pilot works out your heat loss from the last 60 days instead of waiting for new ones. It needs the myVAILLANT integration, and room and outdoor temperatures in Home Assistant for those days. Vaillant limits how often it can be asked, so live readings may pause for up to an hour afterwards.
- **It learns how well your house holds heat.** Days when the house warmed up or cooled down, such as after a holiday, now show how much heat it stores. Homes held at a steady temperature could wait for this indefinitely, and heating control waits for it. It also looks back four months instead of six weeks.
- **The likely range on heat loss is wider, and more honest.** Cold days come in runs, and a run of similar days tells you less than the same number of separate ones.
- **Hot water control no longer waits for the house to be learned.** If you have allowed control and chosen a hot water entity, the cylinder is reheated in the cheapest hour from the first day. Only heating waits for the learning. To leave hot water alone, set its entity to None on the Settings tab.
- **Much faster, and a much smaller database.** Every weather and solar forecast was being kept, millions of rows within weeks, which made the Forecast tab take up to half a minute and swelled Home Assistant's backups. Only the newest is kept now. The old ones are cleared the first time this version starts.
- **Shows that it is starting** after a restart or a power cut, instead of a "502 Bad gateway" page.

## 0.10.5

- **It says when it is waiting.** With control switched on, the page said "Being controlled" even while Heat Pump Pilot was still learning your house and had not touched anything. It now says what it is waiting for.
- **One outdoor temperature instead of two.** The survey temperature and the design temperature are the same figure for nearly everyone, so there is one box, next to your surveyed heat loss. What you had entered is carried over.
- **Allow control explains the greyed-out button.** When a tick is needed first, it says so.
- The starting price for heating oil is 88p a litre, closer to what it costs now. A price already saved is not changed.

## 0.10.4

- **Settings hides what you do not need.** With Octopus, the boxes for typing your electricity prices are gone while your prices are being read. They come back if the prices stop arriving, and stay if you have typed your own.
- **Boiler efficiency is a percentage.** Type 85 instead of 0.85. The value you had is kept.

## 0.10.3

- **No more "502" errors after an update.** While Heat Pump Pilot starts, which takes about a minute, the page says so and carries on by itself.
- The gas price no longer says "region estimated" for the first day when your Octopus tariff already gives the region.

## 0.10.2

- **Real gas prices.** The gas comparison used a fixed 6.24p, well below what gas now costs. It now looks up the price Octopus published for your region on each day, standing charge included. Choose Flexible, Tracker, a 12 month fix or your own price on the Settings tab. No Octopus account is needed. If you had typed your own price, it is kept.
- **Your battery counts.** The heat pump was charged at the grid price at that moment, even when it ran on electricity bought cheaply overnight. It now uses what the battery's electricity cost to buy.
- **Home import by day is right.** Each half hour kept only its first few minutes, so daily figures were far too low. Totals over longer periods were not affected.
- **You can see when days are missing.** Energy costs says how many days of the period have heat pump figures, and a day without them shows a dash instead of zero.

## 0.10.1

- **You are told when myVAILLANT is not fetching energy figures.** The integration leaves this off unless you choose it, and without it Heat Pump Pilot has nothing to learn from. The Overview now says so, with the option to turn on. New installs see it too; before, it appeared only on System health and only after figures had arrived once.

## 0.10.0

Most of this release is by [@cjcharles0](https://github.com/cjcharles0). Thank you, and thank you to everyone who reported a problem.

**If Heat Pump Pilot could not find your heat pump before, update and restart it, then open System health.**

- **The install button in the README works.** It pointed to an address that does not exist, so adding the repository that way failed.
- **Electricity prices for any supplier.** If you are not with Octopus, enter your start times and prices on the Settings tab, for example `00:00 7.9, 05:00 26.5`. A change applies from today and does not rewrite what past days cost.
- **A new look.** Clearer headings, larger text and figures, statuses you can tell apart at a glance, and the screens listed down the side with what Heat Pump Pilot is doing underneath. On a phone the screens are a bar along the bottom and the plan reads down the page instead of sideways. Light and dark both follow your device. The page no longer fetches its font from Google.
- **Two homes on one Vaillant account are never mixed up.** Every reading now comes from one home: the one with the same name as your Home Assistant, or otherwise the one with most sensors. System health says which.
- **Compare with oil as well as gas.** Choose the fuel on the Settings tab and enter your price per litre.
- The README and documentation now link to where to report a problem, and say plainly which heat pumps have been tested.
- **A sensor you choose on System health now shows as saved straight away.** Your choice was always stored, but the table kept showing the old sensor until you reloaded the page. The row now changes as soon as you click Use, with the new sensor's own reading. Before, the last value from the old sensor could be shown under the new sensor's name for a few minutes, here and on Overview.
- **A return temperature sensor now improves the whole heating curve check.** Without one, the check assumes the water comes back from the radiators 5 °C cooler than it went out. With one, that 5 °C was still used for part of the sum, which made the water your house needs look hotter than it is if your real difference is smaller. After about 12 hours of heating with the sensor, your own measured difference is used throughout, so the suggested curve may change. The page now says which of the two it is using.
- **Sensors you add to Home Assistant can be chosen without restarting the add-on.** The Change dropdown on System health was filled once, when the add-on started, so a sensor from an integration set up later was missing. The list is now updated whenever you open System health. Opening the page never changes which sensors are in use. A sensor that had no unit when the add-on started can now be chosen as soon as it reports one.
- **The plan says when its savings are a rough estimate.** How well a house holds heat is learned separately from its heat loss, and a home held at a steady temperature may not show it. The plan then used a typical house without saying so. It now says so next to the saving, and Heat Pump Pilot does not move the space heating until it has been learned. The saving also names the hours it covers (up to 48) instead of always saying 24.
- **Whole home import no longer shows £0.00 while smart meter readings are on their way.** The Overview says they have not arrived yet, Energy costs says how many days they cover, and the heat pump's share of the home's electricity compares the same hours for both.
- The Download diagnostics button is now a large button at the bottom of System health.
- Energy costs mentions Intelligent Octopus only if that is your tariff.
- **Heat loss is now found in homes held at a steady temperature.** The house model learned only from half-hourly changes in room temperature. With weather compensation those are mostly sensor rounding, so it could wait forever however many days it had. It now also compares how much heat each day needed with how cold it was, over the last six weeks. Where both methods work they are combined, and the likely range widens if they disagree. The waiting message counts days with the heating on and says when they are too alike to tell.
- **Vaillant sensors are chosen correctly in more homes:** with or without cooling or hot water, with an indoor station or boiler alongside the heat pump, and when you have renamed the entities. All six energy figures come from the same heat pump.
- **System health says what to change in the myVAILLANT integration** when it has stopped fetching energy for two days, or when energy sensors it needs are disabled.
- Air conditioners, fridges and dehumidifiers are no longer taken for the heat pump's compressor or defrost sensor.
- **Vaillant energy figures are matched by what each sensor reports, not by its entity id.** The myVAILLANT integration identifies energy sensors by their position in Vaillant's list. When that list changes (cooling added, for example) an entity keeps its old id and carries a different reading. On an aroTHERM plus, heating electricity was in an entity called "earned environment energy domestic hot water", so space heating showed as hot water and nothing added up. Sensors whose id ends in `_2` for the same reason are found too. Readings already stored under the wrong heading are removed on the first start.
- **Energy now comes from the integration's own hourly statistics when it has them** (myVAILLANT 0.9.17 and later). The sensors arrive in lumps, lose energy that Vaillant reports late, and miss whole days when its limit is reached. The hourly statistics put every figure in the right hour and fill those gaps in afterwards. Hours nobody reported stay unknown rather than counting as zero.
- A day with a little standby electricity and no heat at all no longer counts as figures that do not add up.
- **A sensor you choose by hand keeps its unit conversion (issue #4).** The conversion was worked out when you chose the sensor, then worked out again every time the add-on started, from a snapshot of Home Assistant. If the sensor was unavailable at that moment it could arrive with no unit, and the conversion fell back to none: 342 W was stored as 342 kW and shown as 342,000 W. The conversion saved with your choice is now used from then on. It changes only if the sensor later reports a different unit that can be converted (say W changed to kW in Home Assistant), and System health notes that. A sensor that isn't reporting a unit can't be chosen for a reading that needs converting (power, energy, prices, wind); you're asked to try again once it reports one. Hand-picked sensors also no longer show the quality "unavailable".
- **Heat reported with no electricity is flagged, not shown.** A day where the heat pump reports heat delivered but no electricity used for it (which happened when sensors were matched to the wrong reading, see above) was treated as "idle", so the Overview's energy diagram showed it as hot water. It now counts as figures that do not add up: left out of efficiency, tagged on Energy costs, and explained in place of the diagram.
- **Sensors that are briefly unavailable when the add-on starts are no longer dropped.** Discovery runs at start-up, and an entity that was "unknown" or "unavailable" at that moment (myVAILLANT's energy sensors often are for a while) was left out completely: no history and no live readings until the next restart. A clear name match now stays mapped, its history is imported, and live readings resume when the entity comes back.
- **A sensor with no history gets the full history import on the next start**, not just the usual two-day top-up.
- **Cosy, Go and other time-of-use tariffs show their real night prices on the Forecast tab.** Every tariff was given Intelligent Octopus Go's guaranteed cheap window (23:30 to 05:30), so on Cosy the standard-rate hours from 00:00 to 04:00 showed as cheap, and the rule-based plan treated them as cheap too. Only Intelligent Octopus Go keeps that window now; other tariffs use their published rates, with the cheapest rate shown as cheap hours. Beyond the prices Octopus has published, the same hours as the latest published day are assumed (shown faded), looking back up to a week so the early hours are covered too. The note above the chart mentions Intelligent Octopus dispatches only on Intelligent Octopus Go.
- **Energy costs for past days now have prices.** On first start the add-on fetches 60 days of energy history, but Home Assistant's Octopus integration only holds yesterday's, today's and tomorrow's rates, so older days had energy and no cost. Past unit rates for your current tariff are now fetched from Octopus's public price list (no account or API key needed); the request uses UTC "Z" times, which Octopus accepts. Only half-hours with no stored rate are filled.
- **The hot water entity is chosen for you, like the climate entity.** If there is one myVAILLANT water heater (or only one water heater at all), Settings preselects it. This only happens while Allow control is off, so nothing starts being adjusted without you switching control on.
- **Vaillant heat pumps other than the aroTHERM Pro are now recognised.** Discovery looked for entity names containing `arotherm_pro`, so on an aroTHERM plus (and other models) the energy counters were never found and thermal modelling could not start ("missing hp_elec_heating_kwh, hp_heat_heating_kwh"). It now matches the reading itself (`consumed_electrical_energy_heating`, `heat_generated_heating` and so on) on any myVAILLANT device, and still ignores the indoor unit's backup heater counters.
- **The Change dropdown on System health is never empty.** It used to list only entities discovery recognised by name, so an unrecognised sensor could not be chosen by hand. It now also lists every entity that gives the right type of reading in a usable unit, marked "right type of reading, name not recognised".
- **Weather forecasts work whatever your weather entity is called.** The add-on asked Home Assistant for `weather.weather_forecast` only, so with any other name (`weather.openweathermap`, Met.no's `weather.forecast_home`) every collection logged "Service call requested response data but did not match any entities" and the Forecast tab had no weather. It now uses a weather entity that offers hourly forecasts, and System health says which one, or that none was found.
- The house model's waiting message now says it needs about 7 cold days to measure heat loss accurately, rather than "about 7 days", which read as broken once more than 7 days had passed in mild weather. The count now says "days of data".
- The Vaillant energy manager note on System health no longer reads as if EnergyPLUS or EEBUS had been found. It shows for every myVAILLANT install, and now says "if EnergyPLUS or EEBUS is switched on".

## 0.9.1

- The add-on store logo no longer shows the old PredHeat name; it is now just the house icon.

## 0.9.0

**Heat Pump Pilot, properly renamed. This is a new add-on as far as Home Assistant is concerned, so existing installs need a one-off move.**

- The repository is now `https://github.com/buildwithrhys/heat-pump-pilot`, the add-on ID is `heat_pump_pilot`, the sensor shared with Predbat is `sensor.heat_pump_pilot_plan`, and environment settings for running outside Home Assistant start `HEAT_PUMP_PILOT_` instead of `PREDHEAT_`.
- **Moving from PredHeat:**
  1. Settings, Add-ons, Add-on Store, three-dot menu, Repositories: remove the old `predheat` address and add `https://github.com/buildwithrhys/heat-pump-pilot`.
  2. Install Heat Pump Pilot from the store and start it. It fetches the last 60 days of history from Home Assistant on first start, so your costs and the learned house model come back on their own within the first collection.
  3. Re-enter anything you changed on the Settings tab (operating mode, gas price and standing charge, survey figures, Allow control and its climate entity). They are not carried across.
  4. In Predbat's apps.yaml change `sensor.predheat_heat_pump_plan$extra` to `sensor.heat_pump_pilot_plan$extra`.
  5. Uninstall the old PredHeat add-on. Its old sensor disappears with it.
- Not carried across: the control log, heating curve changes made from the page (their Undo), and trial-day history.

## 0.8.0

- **PredHeat is now called Heat Pump Pilot.** Predbat has its own built-in feature called Predheat, and now that the two work together the shared name was confusing. Only the name you see changes: the add-on store listing, the sidebar, the dashboard and the docs. Your settings, learned data and history are untouched. The add-on's internal ID stays `predheat`, and the sensor Predbat reads stays `sensor.predheat_heat_pump_plan` (its display name is now "Heat Pump Pilot plan"), so nothing in your Predbat apps.yaml needs changing. Entries below this one use the old name.

## 0.7.0

- **The standing charge is never pro-rated.** The Overview's "Today so far" row showed a share of the daily standing charge that grew through the day (£0.32 at 14:12), which looked like a running cost. That card is gone, and nothing in that row includes the standing charge. Wherever a whole-house cost is shown (whole home import on Energy costs) the standing charge appears once, as "Standing charge (fixed, per day)", at the full daily rate from the Octopus integration times the number of days. The tariff comparison now also charges whole days rather than a fraction of a day.
- **Fairer "same heat on gas".** New optional setting: gas standing charge in p/day (Settings, Comparisons; not set by default). When set, it is added to the gas side for each day compared, since a household on gas pays it on top of the gas used. Your electricity standing charge stays out of both sides, because you pay it either way. The card's small print says whether the gas standing charge is included.
- Checked, with tests: the optimiser's half-hourly costs and the plan shared with Predbat (`sensor.predheat_heat_pump_plan`) use unit rates only and are unaffected by the standing charge.

## 0.6.4

- While PredHeat is still learning your house, the plan it shares with Predbat is a flat 48 hours of zeros rather than empty, so Predbat always has valid data where you pointed it.

## 0.6.3

- **Fixed: settings and on/off flags shown as "not updating" when nothing was wrong.** Home Assistant only records a new time when a value changes, so a heating curve, minimum flow, cut-off, hot water mode, boost switch, energy manager state, off-peak or dispatching flag that held for hours looked stuck. Readings now fall into two kinds. Temperatures, pressure and power are flagged after 2 hours without a new reading, counting Home Assistant's "last reported" time, which moves even when the value is unchanged. Settings, modes, flags, prices and energy counters are flagged only if the entity becomes unavailable or its whole integration stops sending. Each flag says why in its tooltip. The Overview tiles and System health now use the same check (System health had missed the 0.2.3 fix).
- Steady values are no longer mistaken for gaps in the data. When Home Assistant confirms an unchanged temperature or setting, PredHeat stores a confirmation reading at most every 30 minutes, so the house model and the heating curve check see a steady indoor temperature as data rather than a hole. Energy counters are not touched.

## 0.6.2

- **Fixed: a dashboard left open across an update kept showing the old version.** Home Assistant keeps the PredHeat panel loaded, and the page itself could be cached, so after updating to 0.5.0 the System health tab could still be the old page with no Predbat section. The page is now never cached, and it shows a notice with a reload link when PredHeat has been updated since it was opened.
- Predbat's plan counts as fresh when any of its plan entities has just updated, not only the grid one.
- The Predbat cards can no longer take the whole System health tab down if the shared plan cannot be worked out; the card says why instead.

## 0.6.1

- The plan shared with Predbat now includes hot water when PredHeat moves the cylinder reheat (a hot water entity is chosen on the Settings tab), on the same basis as heating: only what is planned above what the same half hour used on average over the last 7 days.

## 0.6.0

- **Share PredHeat's plan with Predbat.** PredHeat publishes `sensor.predheat_heat_pump_plan` in Home Assistant in the format Predbat reads as an extra load forecast. Add `sensor.predheat_heat_pump_plan$extra` to `load_forecast` in Predbat's apps.yaml and Predbat will plan the battery around the heating PredHeat intends. Because Predbat's own forecast already includes the heat pump from past days, only heating above what recent days used is shared, so nothing is counted twice. It carries nothing while PredHeat is not controlling the heating, or on trial days run by your ordinary thermostat. System health shows what is being shared and the exact lines to add; "Share PredHeat's plan with Predbat" on the Settings tab turns it off. Checked against Predbat's own parsing code.

## 0.5.0

- **Predbat.** If Predbat is installed, PredHeat now reads its battery and solar plan (read only; nothing in Predbat is changed) and works out what extra heating would really cost in each half hour. Solar you would otherwise export costs only the export payment you give up; the battery costs what Predbat values stored energy at; the rest is the grid price. The planner uses these prices, so it no longer treats 5pm as expensive when your battery is covering the house. The Forecast tab draws the cost line over the price chart, System health shows whether the plan is in use and why not, and "Use Predbat's battery plan" on the Settings tab turns it off. Without Predbat nothing changes.

## 0.4.0

- **Heating curve check**, on the Overview under Your house. From the last 14 days of your own data PredHeat measures how much heat your radiators give out and, with your learned heat loss, works out the water temperature your house actually needs at each outdoor temperature. It shows that against what your controller asks for, suggests a heating curve (and, where it helps, a minimum flow temperature and outdoor cut-off), and estimates the saving. Rooms that run cold in a band of weather override any suggestion to go lower.
- **Change it from the page.** Where Home Assistant offers the setting as an adjustable entity, a Change button sets it on your Vaillant controller once, after a confirmation naming the entity and both values. PredHeat never changes these settings by itself. Each change stays within the entity's own range and a sensible step, is recorded in the control log, and can be undone from the same place. After a change the check looks only at heating since then, and "Since your last change" compares efficiency against what the previous week predicted for the same weather.
- **Fixed: the 0.3.1 tariff comparison fix was not running.** A stale copy of the 0.3.0 tariff comparison further down the same file replaced it, so the Tariffs tab still divided by unpriced kWh and your tariff's row used the standard rates. The stale copy is removed and a test now fails if any method is defined twice.
- The simulator offers the three settings as adjustable entities, so the change and undo can be tried without a real system.

## 0.3.1

Fixes for wrong figures found on the pilot. Each has a test that failed before the fix.

- **Space heating heat was mostly lost (COP 0.15 over 7 days).** Root cause: the plausibility guard added in 0.2.3 rejected any rise faster than 25 kWh per hour since the previous reading. myVAILLANT publishes hourly figures one to two hours late and sometimes several at once, minutes apart; a 2 kWh heat lump three minutes after the last update looked like 40 kWh per hour and was thrown away, while the electricity lumps (4.7 times smaller) mostly passed. Each counter now has a profile (how fast it can rise, how late its data arrives, whether it is a daily total): late lumps are accepted and spread over the time before they arrived; a daily total that drops across local midnight is a reset even when the first new figure is large; a reading below the running maximum is a restatement and never counted twice.
- **Heat must add up.** Free heat from outside air now comes from the earned-environment sensors. Each day is checked: heat delivered must equal electricity plus outside air within 10%. Days that fail are flagged and left out of efficiency, cost-of-heat and gas comparison figures; a COP below 1 is never shown.
- **Whole-home import inflated.** A step across a long hole in the readings could be counted as consumption. For meters, a rise across a gap of more than two hours is no longer attributed, a rise faster than a 100 A supply allows is discarded, and every discard is logged as a data quality event. History is now fetched using Home Assistant's running sum, which handles daily resets; old history rows taken from the restarting daily figure are removed once and the full 60 days are fetched again.
- **Tariff replay did not reconcile.** "What you paid" priced only the half-hours with a stored price but divided by all the kWh, so the effective rate was understated. Now every tariff, including yours, is priced on exactly the same half-hours, the share covered is shown, your own tariff's row uses your actual prices including Intelligent Octopus slots, and a reconciliation compares your tariff's standard rates with what you paid. A tariff is only called cheaper than what you paid if it is. The cheap window was already applied in UK local time; a test now proves it across the October clock change.
- **Annual estimate.** The climate comes from the tariff region (K is south west and south Wales), only days with complete, plausible import count, no estimate is shown until there are 14 of them, and with solar present it is labelled an upper estimate because solar is not modelled.
- **Plan text.** Planned (unconfirmed) Intelligent Octopus slots are priced at the standard rate when planning, and a future slot the integration has already re-priced is treated as planned until it starts, so cheap windows and hot water slots line up with the price chart. A coast no longer claims a saving; each saving says what it is measured against.
- **Days without data** show "no data", are left out of totals and averages, and the period shows how many days it covers.
- **Download diagnostics** on System health: raw readings, the half-hours derived from them by this release and by 0.3.0, everything discarded and why, daily totals and the daily heat balance for the last 30 days.

## 0.3.0

- The plan now runs 48 hours ahead when prices allow, and every recorded plan is backtested: the cost the model expected for the heating is compared with what it actually cost at the prices PredHeat had at the time. The result sits under Forecast accuracy on System health.
- Forecast tab shows the planned heat output and the cost per half hour against an ordinary thermostat.
- Hot water control: choose a water_heater entity on Settings and PredHeat raises the cylinder target during a planned reheat and restores it afterwards, under the same guards and the same log.
- Trial mode: alternates whole days between PredHeat acting and your ordinary thermostat, and reports the heating cost per degree-day for each group with a margin of error, so the saving is measured rather than claimed. On the Energy costs tab.
- Tariffs tab: EV charging and home battery what-ifs; "Use published rates for my region" fetches current unit rates and standing charges from the Octopus API for each tariff (no account needed) and makes Agile replayable; a typical-year estimate of annual consumption from your own data and the climate of your area, used for the "year at this rate" figures.
- Open-Meteo irradiance (no key) feeds the house model's solar term when the home location is known.

## 0.2.4

- Every tab passed against the "no unanswered questions" rule: each number carries its unit and period in plain words, technical units are translated with the technical form in a tooltip, badges say why they are there, unknown states say what they are waiting for, and every technical term has a tooltip drawn from one glossary. The list of what changed and why is in `docs/ui-audit-2026-10-26.md`; the rule itself is in `CLAUDE.md` and governs future UI work.
- Forecast legend speaks plainly (cheap hours, confirmed EV charging slot, planned slot that may move, standard rate); planner notes describe your house in kW and hours rather than W/K.
- System health: status pills read live / found, not updating / not found; data quality reads measured, metered, appliance estimate, PredHeat estimate, forecast.

## 0.2.3

- Fixed: whole-home import still showed a cumulative artefact (25,680 kWh in a day). Two root causes, both now guarded so they cannot regress. First, hourly rows from Home Assistant's long-term statistics can sit on a different baseline from the live sensor; they were stored under the same source and differenced against live readings, so the baseline gap became "consumption". Statistics rows now carry their own source tag, each source is differenced on its own and slots are merged with live readings preferred, and existing rows are re-tagged once on start. Second, there was no bound on how fast a counter may rise; any rise above 25 kWh per hour is now a discontinuity that contributes nothing. A domestic import above 150 kWh a day or 1,000 kWh a week is shown as "Data looks wrong, see System health" on the Overview, the daily table, the energy flow and the Tariffs tab instead of a number. A new `/api/samples?signal=` endpoint shows exactly what the accounting sees.
- Fixed: saving the add-on configuration failed on existing installs ("Missing option control_enabled"). The Configuration tab now has two optional options: collection interval and log level.
- Everything a person changes now lives on the Settings tab: Allow control is a toggle with a confirmation dialog listing the four preconditions and whether each is met; the climate entity is a dropdown of the climate entities PredHeat discovers, with the myVAILLANT zone preselected when there is exactly one; the operating mode is four explained cards; fields save as you change them; one "Reset all to defaults". Every gate change is written to the control log.
- Upgrade keeps your settings: values from the old Configuration tab (operating mode, gas price, boiler efficiency, offset, allow control, climate entity) are carried into the Settings tab once, with one log line per value.
- Stale badges judged by when PredHeat last read the entity successfully, not when its value last changed, so held states such as HEATING are no longer flagged; the tooltip shows the age. Unmapped signals show no leftover values.
- "Your house" wording: no numbers while waiting, fuller efficiency labels, the 7 °C figure only with readings near 7 °C and the −2 °C figure only with readings below 2 °C.
- Energy costs: period presets including this month, last month, this year and custom dates; rows by day, week or month; CSV download. Per-card "estimated" badges replaced by one line under the heading.
- Signal mapping can be changed on System health: pick from the candidates PredHeat scored, or go back to automatic.
- History on first start now covers 60 days (chunked), later starts top up two days; Octopus half-hourly smart meter data is used as the whole-home series when present; readings older than 90 days are thinned to hourly once a day.

## 0.2.2

- "Your house" rebuilt. Heat loss is quoted the way a survey quotes it, in kW at a regional design outdoor temperature taken from your home location (South Wales -3 °C; override in Settings), with the likely range, the surveyed figure beside it when you enter one, and the margin against the heat pump's rated output. Below 30% confidence every model card shows "Waiting for data" with what it is waiting for, how far along it is and when to expect a figure; no numbers, ranges or derived values are printed. The time constant is replaced by a cooling rate at 5 °C outside. Efficiency is the observed average COP over the period with its outdoor range, fitted separately for space heating and hot water, with the 7 °C figure only once there are readings near 7 °C. Every unit and term has a tooltip; W/K lives on the System health tab.
- Settings tab gains design outdoor temperature, surveyed heat loss and its outdoor temperature, and heat pump rated output. The survey is used as a prior for the model.
- Energy flow diagram scoped to the heat pump only: electricity by origin and free heat from outside air in, space heating, hot water and standby out, balanced with any residual shown as unaccounted; a plain-English ratio line and a one-sentence whole-house context; a sanity guard that refuses to draw implausible figures and points at the Signal mapping table.

## 0.2.1

- Fixed: whole-home import, costs, the Tariffs tab and the heat loss fit were inflated by lifetime meter readings. Hourly history rows were stamped at the start of the hour while carrying the end-of-hour value, so interleaved live readings looked like meter resets and the full register value was added each hour. History is now stamped correctly, a decrease only counts as a reset when the counter restarts near zero, and mis-stamped rows from earlier releases are removed on first start and re-fetched.
- The add-on Configuration tab now holds five options: data source, collection interval, log level, allow control, climate entity. Operating mode, setpoint offset, gas price and boiler efficiency moved to a new Settings tab in the dashboard and apply without a restart. Earlier values are migrated once. Location and time zone come from Home Assistant. The unused API key options are gone until a release uses them.
- Dashboard: wider layout, thousands separators, UK dates on the costs chart, dashes for days without data and a flag for days with missing prices, aligned forecast axes, heat loss shown as "still learning" until the range excludes zero, energy flow stays readable when the rest of the home dwarfs the heat pump, Tariffs tab identifies your current product correctly and shows your region, System health source column no longer wraps letter by letter and banners carry severity.
- Derived figures are cached between polls, so the Forecast and Tariffs tabs open at once.

## 0.2.0

- Model-based optimiser: a 24-hour dynamic programme on the fitted building and heat pump models, prices and weather. Explains each action, predicts the indoor temperature, and reports the saving against a plain thermostat on the same model. Takes over from the rule-based plan automatically once the building model is identified.
- Heat pump efficiency model: COP against outdoor temperature from your own data, with observed capacity. Shown on the Overview.
- Forecast accuracy on the System health tab: recorded plans are scored against measured indoor temperature once their horizon has passed.
- Controlled live optimisation, off by default: with "Allow control", an operating mode of balanced or max_savings and a named climate entity, PredHeat moves the room setpoint by small offsets. Hands back on stale data, manual change, cold house or shutdown. Every action is logged.
- Tariffs tab: replays your consumption on Intelligent Go, Go, Cosy and Flexible with indicative rates; editable through tariffs.yaml in the data directory.
- "Same heat on gas" comparison on the Overview and Energy costs tabs, with gas price and boiler efficiency options.
- Discovery fixes verified on the pilot: EV charger power, import and export rates, standing charge and off-peak now map to the right Octopus and Hypervolt entities; switches and energy counters can no longer be picked for power or boolean signals; duplicate "_2" entities are skipped.
- New look: light, airy, cyan accent, flat cards, pill tabs.

## 0.1.1

- Heat loss figure on the Overview, fitted from your own data, with range, cold-day kW, time constant and confidence. Saved as a building model version at most every six hours. New `/api/heat-loss` endpoint.
- "What PredHeat would do": a 24-hour rule-based plan (hot water, pre-heat, coast) with a reason per line, shown on the Overview and Forecast tabs in both modes. Shadow mode records every plan.
- Energy flow diagram on the Overview (today) and Energy costs (chosen period).
- Energy costs table and chart use UK date formatting.
- Add-on icon and logo, option names and descriptions on the Configuration page.
- Documentation rewritten for users.

## 0.1.0

- First add-on release. Phase 0 discovery and Phase 1 data platform.
- Reads Home Assistant through the Supervisor proxy, no long-lived token needed.
- Dashboard served through ingress from the add-on sidebar panel.
- Read-only: active control is disabled and cannot be enabled from the add-on.
