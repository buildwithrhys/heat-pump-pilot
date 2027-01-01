import { useEffect, useState } from "react";
import { ChartLine, HeartPulse, House, PoundSterling, Settings, Zap, type LucideIcon } from "lucide-react";
import { api, MODE_LABEL, type Overview } from "./api";
import OverviewPage from "./pages/OverviewPage";
import CostsPage from "./pages/CostsPage";
import ForecastPage from "./pages/ForecastPage";
import SystemPage from "./pages/SystemPage";
import TariffsPage from "./pages/TariffsPage";
import SettingsPage from "./pages/SettingsPage";

/** Each screen: its name, the short one the phone bar has room for, and the line under its title. */
const SCREENS: { name: string; short: string; icon: LucideIcon; about: string }[] = [
  { name: "Overview", short: "Overview", icon: House, about: "How your heating is running and what it has cost today" },
  { name: "Energy costs", short: "Costs", icon: PoundSterling, about: "What the heat pump used, delivered and cost" },
  { name: "Forecast", short: "Forecast", icon: ChartLine, about: "The next day's weather, prices and heating" },
  { name: "Tariffs", short: "Tariffs", icon: Zap, about: "Your electricity prices, and how others compare" },
  { name: "System health", short: "Health", icon: HeartPulse, about: "What is being read, and how far the learning has got" },
  { name: "Settings", short: "Settings", icon: Settings, about: "Control, prices and comparisons" },
];
/** What the heating is doing, in the words a reader needs: if it is being left alone, why. */
const HEATING: Record<string, string> = {
  off: "Not being controlled",
  controlling: "Being controlled",
  first_check: "On, waiting for its first check",
  learning: "Not yet, still learning your house",
  plan: "Not yet, waiting for a plan",
  reading: "Paused, no recent room temperature",
  override: "Paused, you changed the thermostat",
  trial: "Your thermostat's day in the trial",
  cold: "Paused while the house is cool",
  failed: "Paused, could not reach the thermostat",
};
type Tab = string;
const known = (t: string | null): Tab => (SCREENS.some((x) => x.name === t) ? (t as Tab) : "Overview");

export default function App() {
  const [tab, setTab] = useState<Tab>(() => {
    try { return known(localStorage.getItem("heat_pump_pilot.tab")); } catch { return "Overview"; }
  });
  const [meta, setMeta] = useState<Pick<Overview, "data_mode" | "operating_mode" | "control_enabled" | "heating_now"> | null>(null);
  const [newVersion, setNewVersion] = useState<string | null>(null);
  const [starting, setStarting] = useState(false);
  useEffect(() => {
    const onStarting = (e: Event) => setStarting((e as CustomEvent<boolean>).detail);
    window.addEventListener("heat_pump_pilot:starting", onStarting);
    return () => window.removeEventListener("heat_pump_pilot:starting", onStarting);
  }, []);
  useEffect(() => {
    const onStale = (e: Event) => setNewVersion((e as CustomEvent<string | null>).detail ?? "");
    window.addEventListener("heat_pump_pilot:stale", onStale);
    return () => window.removeEventListener("heat_pump_pilot:stale", onStale);
  }, []);
  useEffect(() => {
    const read = () => api.overview().then((o) => setMeta(o)).catch(() => setMeta(null));
    read();
    const every = window.setInterval(read, 5 * 60 * 1000);
    const onTab = (e: Event) => setTab(known((e as CustomEvent<string>).detail));
    const onMode = (e: Event) => { const d = (e as CustomEvent<{ mode: string; control: boolean }>).detail; setMeta((m) => (m ? { ...m, operating_mode: d.mode, control_enabled: d.control } : m)); read(); };
    window.addEventListener("heat_pump_pilot:tab", onTab);
    window.addEventListener("heat_pump_pilot:mode", onMode);
    return () => { window.clearInterval(every); window.removeEventListener("heat_pump_pilot:tab", onTab); window.removeEventListener("heat_pump_pilot:mode", onMode); };
  }, []);
  const pick = (t: Tab) => { setTab(t); try { localStorage.setItem("heat_pump_pilot.tab", t); } catch { /* ignore */ } };

  const screen = SCREENS.find((x) => x.name === tab) ?? SCREENS[0];
  const heating = meta?.heating_now && HEATING[meta.heating_now] ? meta.heating_now : meta?.control_enabled ? "controlling" : "off";
  useEffect(() => { window.scrollTo(0, 0); }, [tab]);

  return (
    <div className="shell">
      <aside className="side">
        <div className="brand"><img src="./favicon.svg" alt="" /><span>Heat Pump Pilot</span></div>
        <nav aria-label="Screens">
          {SCREENS.map(({ name, short, icon: Icon }) => (
            <button key={name} type="button" className={name === tab ? "active" : ""} aria-current={name === tab ? "page" : undefined} aria-label={name} onClick={() => pick(name)}>
              <Icon aria-hidden="true" /><span className="long">{name}</span><span className="short">{short}</span>
            </button>
          ))}
        </nav>
        {meta && (
          <dl className="status">
            <div><dt>Mode</dt><dd>{MODE_LABEL[meta.operating_mode] ?? meta.operating_mode}</dd></div>
            <div><dt>Data</dt><dd>{meta.data_mode === "simulated" ? "Simulated" : "Live"}</dd></div>
            <div><dt>Heating</dt><dd className={heating === "controlling" ? "on" : ""}>{HEATING[heating]}</dd></div>
          </dl>
        )}
      </aside>
      <main className="sheet">
      <header className="top">
        <h1>{screen.name}</h1>
        <p>{screen.about}</p>
        {meta && (
          <p className="mode">
            {meta.data_mode === "simulated" ? "Simulated data" : "Live data"} · {MODE_LABEL[meta.operating_mode] ?? meta.operating_mode} · Heating: {HEATING[heating].toLowerCase()}
          </p>
        )}
      </header>
      {starting && <p className="note" role="status">Heat Pump Pilot is starting. This takes a minute or two after an update or a restart, and longer the first time. The page carries on by itself.</p>}
      {newVersion !== null && (
        <p className="note warn" role="status">
          Heat Pump Pilot has been updated{newVersion ? ` to ${newVersion}` : ""} since this page was opened, so some of what you see may be missing or out of date.{" "}
          <button type="button" className="linkish" onClick={() => window.location.reload()}>Reload to see the new version</button>
        </p>
      )}
      {tab === "Overview" && <OverviewPage />}
      {tab === "Energy costs" && <CostsPage />}
      {tab === "Forecast" && <ForecastPage />}
      {tab === "Tariffs" && <TariffsPage />}
      {tab === "System health" && <SystemPage />}
      {tab === "Settings" && <SettingsPage />}
      </main>
    </div>
  );
}
