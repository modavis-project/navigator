import { useState } from "react";
import { useUiLocale } from "./uiLocale";
import "./historicalEraRange.css";

export default function HistoricalEraRange({ from, to, change }: { from: number; to: number; change: (from: number, to: number) => void }) {
  const { t } = useUiLocale();
  const [start, setStart] = useState(String(from));
  const [end, setEnd] = useState(String(to));
  const [invalid, setInvalid] = useState(false);
  return <form onSubmit={event => {
    event.preventDefault();
    if (Number(start) > Number(end)) {
      setInvalid(true);
      return;
    }
    setInvalid(false);
    change(Number(start), Number(end));
  }}>
    <fieldset className="historical-era-range">
      <legend>{t("map.era.range", "Era range", "Zeitraum")}</legend>
      <label>{t("map.era.from", "From", "Von")}
        <input type="text" inputMode="numeric" pattern="[1-9][0-9]{3}" required value={start}
          aria-invalid={invalid} onChange={event => { setStart(event.currentTarget.value); setInvalid(false); }} />
      </label>
      <label>{t("map.era.to", "To", "Bis")}
        <input type="text" inputMode="numeric" pattern="[1-9][0-9]{3}" required value={end}
          aria-invalid={invalid} onChange={event => { setEnd(event.currentTarget.value); setInvalid(false); }} />
      </label>
      <button type="submit" className="secondary">{t("map.era.applyRange", "Apply range", "Zeitraum anwenden")}</button>
      {invalid && <p role="alert">{t("map.era.invalidRange", "The end year must follow or equal the start year.",
        "Das Endjahr muss gleich dem Startjahr sein oder danach liegen.")}</p>}
    </fieldset>
  </form>;
}
