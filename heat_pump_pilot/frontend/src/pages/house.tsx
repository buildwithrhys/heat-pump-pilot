import { useEffect, useState } from "react";
import { Term } from "../glossary";
import { api, num, type HistoryFetch, type HeatLoss, type HeatPump, type EndUseEfficiency } from "../api";

/** Small "i" with a browser tooltip, for units and terms. */
const Info = ({ text }: { text: string }) => <span title={text} aria-label={text} style={{ cursor: "help", marginLeft: 6, color: "var(--tertiary)", fontSize: 13, border: "1px solid var(--border)", borderRadius: "50%", padding: "0 5px" }}>i</span>;

function Waiting({ title, reason, tip }: { title: string; reason?: string; tip: string }) {
  return (
    <div className="card">
      <h3>{title}<Info text={tip} /></h3>
      <div className="big" style={{ fontSize: 18, lineHeight: "24px" }}>Waiting for data</div>
      <div className="sub">{reason}</div>
    </div>
  );
}

export function YourHouse({ hl, hp }: { hl: HeatLoss; hp: HeatPump }) {
  const ok = hl.status === "ok" && hl.design_kw != null;
  return (
    <div className="grid">
      {!ok ? (
        <Waiting title="Heat loss" reason={hl.reason} tip="Heat loss is how much heating power the house needs to hold 21 °C inside at the design outdoor temperature, the way a heat loss survey quotes it." />
      ) : (
        <div className={`card ${hl.survey_disagrees ? "warn" : ""}`}>
          <h3>Heat loss<Info text={`${hl.heat_loss_w_per_k} watts per °C of inside/outside difference (range ${hl.ci_low_w_per_k} to ${hl.ci_high_w_per_k}). Design temperature ${hl.design_outdoor_c} °C for ${hl.design_region}; change it in Settings.`} /></h3>
          <div className="big">{num(hl.design_kw, 1, " kW")}</div>
          <div className="sub">
            of heat needed to hold {hl.design_indoor_c} °C indoors when it is {hl.design_outdoor_c} °C outside. Best estimate so far: the true figure could be anywhere from {num(hl.design_kw_low, 1)} to {num(hl.design_kw_high, 1)} kW, and colder days narrow it down<Term k="heat_loss_range" />
            {hl.survey ? ` · your survey said ${num(hl.survey.kw_at_design, 2, " kW")}${hl.survey_disagrees ? ", which is outside that range and worth a second look" : ", which fits"}` : ""}
            {hl.rated_kw != null && hl.rated_margin_kw != null ? ` · your ${num(hl.rated_kw, 0, " kW")} heat pump ${hl.rated_margin_kw >= 0 ? hl.design_kw_high != null && hl.design_kw_high > hl.rated_kw ? `covers the best estimate, but not quite the top of that range` : `covers all of that range` : `falls ${num(-hl.rated_margin_kw, 1, " kW")} short`}` : ""}
          </div>
        </div>
      )}
      {ok && hl.cooling_rate_c_per_h_at_5c != null ? (
        <div className="card">
          <h3>How fast it cools<Info text={`Time constant ${hl.time_constant_h} hours; the fabric stores about ${hl.capacity_kwh_per_k} kWh per °C${hl.internal_gain_kw != null ? `; internal gains about ${hl.internal_gain_kw} kW` : ""}.`} /></h3>
          <div className="big">{num(hl.cooling_rate_c_per_h_at_5c, 1, " °C/h")}</div>
          <div className="sub">with the heating off at 5 °C outside, starting from 21 °C</div>
        </div>
      ) : ok ? (
        <Waiting title="How fast it cools" reason="The heat loss is known but the house's thermal mass is not pinned down yet. It needs a few periods with the heating off." tip="How quickly the indoor temperature falls with the heating off, which depends on heat loss and the thermal mass of the fabric." />
      ) : null}
      <Efficiency e={hp.heating} lookback={hp.lookback_days} why={hp.why_differs} />
      <Efficiency e={hp.hot_water} lookback={hp.lookback_days} why={hp.why_differs} />
      {ok && (
        <div className="card">
          <h3>Based on<Info text={hl.model_type === "daily_balance" ? `Complete days with the heating on. Heat Pump Pilot compares how much heat each day needed with how cold it was outside.` : `Half-hour readings where indoor temperature, outdoor temperature and heat delivered were all present. Heating ran ${num(hl.heating_hours, 0)} hours in the window.`} /></h3>
          <div className="big" style={{ fontSize: 18, lineHeight: "24px" }}>{hl.samples.toLocaleString("en-GB")} {hl.model_type === "daily_balance" ? "days with the heating on" : "half-hour readings"}</div>
          <div className="sub">{hl.model_type === "daily_balance" ? `from the last ${hl.lookback_days} days` : `over ${hl.days_with_data} ${hl.days_with_data === 1 ? "day" : "days"} (looks back ${hl.lookback_days} days)`}{hl.outdoor_range_c ? `, ${hl.model_type === "daily_balance" ? "averaging " : ""}${hl.outdoor_range_c[0]} to ${hl.outdoor_range_c[1]} °C outside` : ""}</div>
        </div>
      )}
    </div>
  );
}

function Efficiency({ e, lookback, why }: { e: EndUseEfficiency; lookback: number; why: string }) {
  const tip = `COP (coefficient of performance): kWh of heat delivered per kWh of electricity used, from the controller's own energy counters. ${e.running_hours} running hours over ${e.days_with_data} days; looks back ${lookback} days.`;
  if (e.status !== "ok" || e.observed_cop == null) {
    return <Waiting title={`${e.label} efficiency`} reason={e.reason} tip={tip} />;
  }
  return (
    <div className="card">
      <h3>{e.label} efficiency<Info text={tip} /></h3>
      <div className="big">{num(e.observed_cop, 1)}</div>
      <div className="sub">
        average COP, {e.label.toLowerCase()}, last {e.days_with_data} {e.days_with_data === 1 ? "day" : "days"}{e.outdoor_range_c ? `, ${e.outdoor_range_c[0]} to ${e.outdoor_range_c[1]} °C outside` : ""}
        {e.cop_at_7 != null ? <><br />Estimated {num(e.cop_at_7, 1)} at 7 °C outside (the standard comparison point)</> : null}
        {e.cop_at_minus_2 != null ? <><br />Estimated {num(e.cop_at_minus_2, 1)} at −2 °C outside</> : null}
      </div>
      <div className="sub" style={{ marginTop: 6 }}>{why}</div>
    </div>
  );
}

/** Offers to fetch past energy from Vaillant, so a new install need not wait a week to learn the house. */
export function PastEnergy({ offered, onDone }: { offered: boolean; onDone: () => void }) {
  const [f, setF] = useState<HistoryFetch | null>(null);
  const running = f?.state === "running";
  useEffect(() => {
    if (!running) return;
    const t = window.setInterval(() => {
      api.historyFetch().then((x) => { setF(x); if (x.state === "done") onDone(); }).catch(() => undefined);
    }, 4000);
    return () => window.clearInterval(t);
  }, [running]); // eslint-disable-line react-hooks/exhaustive-deps
  if (!offered && !f) return null;
  const start = () => { setF({ state: "running", message: "Asking Vaillant for your past energy. This takes a minute or two." }); api.fetchHistory().then(setF).catch((e) => setF({ state: "failed", message: String(e instanceof Error ? e.message : e) })); };
  return (
    <div className="card" style={{ marginTop: 16 }}>
      <h3>Learn your house sooner</h3>
      <p className="sub" style={{ margin: "4px 0 12px" }}>Vaillant keeps a record of the heat your heat pump has delivered. Heat Pump Pilot can fetch the last 60 days to work out your heat loss, and the last two weeks hour by hour to check your heating curve, instead of waiting for new cold days. Vaillant limits how often it can be asked, so your live readings may pause for up to an hour afterwards.</p>
      <div className="row" style={{ marginBottom: 0 }}>
        {f?.state !== "done" && <button type="button" className="chip primary" disabled={running} onClick={start}>{running ? "Fetching…" : f?.state === "failed" ? "Try again" : "Get my past energy from Vaillant"}</button>}
        {f && <span role="status" className={f.state === "failed" ? "err" : "muted"} style={{ fontSize: 13 }}>{f.message}</span>}
      </div>
    </div>
  );
}
