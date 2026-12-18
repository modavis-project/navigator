import { historicalRegionLabel, type HistoricalRegion } from "./historicalMapState";
import { useUiLocale } from "./uiLocale";

export default function HistoricalSpainCoveragePicker({
  national, municipal, municipalDetail, selected, setChoosingMunicipal, choose,
}: {
  national?: HistoricalRegion; municipal: HistoricalRegion[]; municipalDetail: boolean;
  selected?: HistoricalRegion; setChoosingMunicipal: (value: boolean) => void; choose: (value: string) => void;
}) {
  const { t, intlLocale } = useUiLocale();
  return <>
    <label>{t("historical.spain.coverage", "Spanish boundary coverage", "Abdeckung der spanischen Grenzen")}
      <select value={municipalDetail ? "municipal" : "national"} onChange={event => {
        if (event.currentTarget.value === "municipal") setChoosingMunicipal(true);
        else if (national) { setChoosingMunicipal(false); choose(national.id); }
      }}>
        {national && <option value="national">{t("historical.spain.national", "National census boundaries", "Landesweite Zensusgrenzen")}</option>}
        {municipal.length > 0 && <option value="municipal">{t("historical.spain.municipal", "Municipal detail", "Gemeindegrenzen")}</option>}
      </select>
    </label>
    {municipalDetail && <label>{t("historical.spain.region", "Spanish region", "Spanische Region")}
      <select value={selected?.group === "spain-municipal" ? selected.id : ""} onChange={event => {
        if (event.currentTarget.value) { setChoosingMunicipal(false); choose(event.currentTarget.value); }
      }}>
        <option value="" disabled>{t("historical.spain.choose", "Choose a region", "Region auswählen")}</option>
        {municipal.map(item => <option key={item.id} value={item.id}>{historicalRegionLabel(item, intlLocale)}</option>)}
      </select>
    </label>}
  </>;
}
