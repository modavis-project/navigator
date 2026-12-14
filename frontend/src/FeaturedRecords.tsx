import { useState } from "react";
import { ArrowRight, BookOpen, Building2, FileMusic, History, MapPin, Music2, Network, UserRound, type LucideIcon } from "lucide-react";
import { useUiLocale } from "./uiLocale";
import "./FeaturedRecords.css";

const topics = {
  history: ["Instrument history", "Orgelgeschichte"],
  evidence: ["Reading sources", "Quellen vergleichen"],
  people: ["People & workshops", "Personen und Werkstätten"],
  places: ["Places & maps", "Orte und Karten"],
  music: ["Sound & scores", "Klang und Noten"],
} as const;

type Topic = keyof typeof topics;
type Text = readonly [english: string, german: string];
type Link = { label: Text; href: string };
type Example = {
  topic: Topic;
  icon: LucideIcon;
  title: Text;
  detail: Text;
  open: Link;
  related?: Link;
  timeline?: { date: string; label: Text }[];
};

// Keep this selection local to the page. Opening the guide should never fetch every record.
const selection: Example[] = [
  {
    topic: "history", icon: History,
    title: ["St. Jacobi, Hamburg", "St. Jacobi, Hamburg"],
    detail: [
      "What survived the fire of 1944? The case of the Schnitger organ burned. Its pipes and windchests survived in storage. Follow the organ through two restorations.",
      "Was blieb nach dem Brand von 1944 erhalten? Das Gehäuse der Schnitger-Orgel verbrannte. Pfeifen und Windladen waren ausgelagert und überstanden den Brand. Die Quellen dokumentieren zwei Restaurierungen.",
    ],
    open: { label: ["Trace the organ’s history", "Orgelgeschichte nachlesen"], href: "/organs/MF06-JGKW-W?tab=history" },
    related: { label: ["Read the 1944 entry", "Eintrag von 1944"], href: "/events/event%3Ar13%3Abd502c44f1653cdb5130372e" },
    timeline: [
      { date: "1944", label: ["Loss of the case", "Verlust des Gehäuses"] },
      { date: "1950–1961", label: ["Restoration by Kemper", "Restaurierung durch Kemper"] },
      { date: "1989–1993", label: ["Jürgen Ahrend reconstructs the case", "Jürgen Ahrend rekonstruiert das Gehäuse"] },
    ],
  },
  {
    topic: "people", icon: Network,
    title: ["Network overview", "Netzwerkübersicht"],
    detail: [
      "Which workshops are linked to Walcker? Compare two names to see which organs they have in common.",
      "Welche Werkstätten werden bei denselben Orgeln wie Walcker genannt? Vergleichen Sie zwei Namen.",
    ],
    open: { label: ["Explore Walcker’s network", "Walckers Netzwerk erkunden"], href: "/connections?focus=MDVS%3AENTY%3AHP7R-VT8E-E&type=actor&layer=shared&overview=focus" },
    related: { label: ["Whole network", "Gesamtes Netzwerk"], href: "/connections?overview=all" },
  },
  {
    topic: "evidence", icon: BookOpen,
    title: ["Cologne Cathedral, nave organ", "Kölner Dom, Langhausorgel"],
    detail: [
      "The catalogue reports 53 stops. The transcription contains 55 rows. Compare the stated total with the entries in the specification.",
      "Der Katalog nennt 53 Register. Die erfasste Disposition umfasst 55 Zeilen. Vergleichen Sie die angegebene Registerzahl mit den einzelnen Einträgen.",
    ],
    open: { label: ["Inspect the specification", "Disposition prüfen"], href: "/organs/S31R-NHKY-Y?tab=specification" },
  },
  {
    topic: "people", icon: UserRound,
    title: ["Andreas Silbermann", "Andreas Silbermann"],
    detail: [
      "Start with the builder’s life dates, then follow his links to organs and the sources behind each attribution.",
      "Erkunden Sie das Leben des Orgelbauers und prüfen Sie, auf welche Quellen sich die Zuschreibungen seiner Orgeln stützen.",
    ],
    open: { label: ["Explore the builder’s work", "Werk des Orgelbauers erkunden"], href: "/people/SADS-Y14M-M" },
    related: { label: ["Compare the Silbermanns", "Die beiden Silbermanns vergleichen"], href: "/connections?focus=MDVS%3AENTY%3A8Z9J-A25M-M&type=actor&layer=shared&other=MDVS%3AENTY%3ASADS-Y14M-M" },
  },
  {
    topic: "places", icon: MapPin,
    title: ["Kitzingen district", "Landkreis Kitzingen"],
    detail: [
      "Browse the municipalities and open the map to distinguish documented sites from approximate locations.",
      "Erkunden Sie die Gemeinden. Auf der Karte sehen Sie, welche Standorte genau und welche nur ungefähr bekannt sind.",
    ],
    open: { label: ["Explore the district", "Landkreis erkunden"], href: "/areas/landkreis-kitzingen~wevUg0kmpkuO8hRr7YDIfWjF1ih-kTfz" },
  },
  {
    topic: "history", icon: History,
    title: ["St. Elizabeth’s, Wrocław", "Elisabethkirche, Breslau"],
    detail: [
      "Fire destroyed the Engler organ in 1976. Compare the original instrument with the reconstruction completed in 2022.",
      "1976 zerstörte ein Brand die Engler-Orgel. Vergleichen Sie das ursprüngliche Instrument mit der 2022 vollendeten Rekonstruktion.",
    ],
    open: { label: ["Original organ", "Ursprüngliche Orgel"], href: "/organs/MM6K-16R2-2?tab=history" },
    related: { label: ["Reconstruction", "Rekonstruktion"], href: "/organs/WCJG-ESPJ-J?tab=history" },
  },
  {
    topic: "music", icon: Music2,
    title: ["Werckmeister 3", "Werckmeister 3"],
    detail: [
      "Read the cent deviations for each pitch and check which publications describe this temperament.",
      "Lesen Sie die Abweichungen der einzelnen Töne in Cent ab und sehen Sie nach, welche Publikationen diese Stimmung beschreiben.",
    ],
    open: { label: ["Examine the tuning", "Stimmung untersuchen"], href: "/temperaments/5hWe3" },
  },
  {
    topic: "people", icon: Building2,
    title: ["E. F. Walcker & Cie.", "E. F. Walcker & Cie."],
    detail: [
      "Look for opus numbers in the workshop names recorded by different sources.",
      "Suchen Sie in den Namensvarianten der Werkstatt nach Opusnummern.",
    ],
    open: { label: ["View the workshop", "Werkstatt ansehen"], href: "/organizations/HP7R-VT8E-E" },
    related: { label: ["Explore the workshop’s connections", "Verbindungen der Werkstatt erkunden"], href: "/connections?focus=MDVS%3AENTY%3AHP7R-VT8E-E&type=actor&layer=shared" },
  },
  {
    topic: "history", icon: History,
    title: ["From Paris to Lyon", "Von Paris nach Lyon"],
    detail: [
      "In 1977 Georges Danion moved an organ from the Palais de Chaillot to the Auditorium in Lyon. Locate the transfer in the instrument’s longer history.",
      "1977 versetzte Georges Danion die Orgel aus dem Palais de Chaillot ins Auditorium in Lyon. Ordnen Sie die Versetzung in die Geschichte der Orgel ein.",
    ],
    open: { label: ["Read the transfer record", "Versetzung nachlesen"], href: "/events/event%3Ar13%3Afa0e31d80b293b6652bd1f81" },
    related: { label: ["Organ in Lyon", "Orgel in Lyon"], href: "/organs/265J-YWG8-8?tab=history" },
  },
  {
    topic: "music", icon: FileMusic,
    title: ["J. S. Bach · BWV 644", "J. S. Bach · BWV 644"],
    detail: [
      "Check the pitch range of the MIDI version of “Ach wie nichtig, ach wie flüchtig” and follow the link to the score.",
      "Prüfen Sie den Tonumfang der MIDI-Fassung von „Ach wie nichtig, ach wie flüchtig“ und folgen Sie dem Link zur Notenausgabe.",
    ],
    open: { label: ["View the score record", "Notenausgabe ansehen"], href: "/scores/mutopia%3A1184" },
  },
  {
    topic: "evidence", icon: BookOpen,
    title: ["Organ building", "Orgelneubau"],
    detail: [
      "See how different source terms map to one vocabulary entry. Follow the terms to documented construction events.",
      "Welche Begriffe stehen in den Quellen für einen Orgelneubau? Folgen Sie den Quellenbegriffen zu den belegten Neubauten.",
    ],
    open: { label: ["Explore the vocabulary", "Vokabulareintrag öffnen"], href: "/vocab/activity-types/organ-building" },
  },
  {
    topic: "people", icon: UserRound,
    title: ["Alexander Schuke", "Alexander Schuke"],
    detail: [
      "Does a source refer to the builder or the workshop? Compare the biographical evidence with the attribution of a 1933 event in Wismar.",
      "Ist der Orgelbauer oder die Werkstatt gemeint? Vergleichen Sie die biografischen Angaben mit der Zuschreibung eines Ereignisses in Wismar von 1933.",
    ],
    open: { label: ["Check the attribution", "Zuschreibung prüfen"], href: "/people/F4A2-9CQ6-6" },
    related: { label: ["Wismar, 1933", "Wismar, 1933"], href: "/events/event%3Ar13%3Ae1599244109fa95425b9d613" },
  },
  {
    topic: "music", icon: Music2,
    title: ["Adriano Fedri, Atri", "Adriano Fedri, Atri"],
    detail: [
      "Follow a Hauptwerk sample set back to the pipe organ at San Giovanni Battista and compare the two descriptions.",
      "Vom Hauptwerk-Sampleset führt ein Link zur Pfeifenorgel in San Giovanni Battista. Vergleichen Sie die beiden Beschreibungen.",
    ],
    open: { label: ["Virtual instrument", "Virtuelles Instrument"], href: "/virtual-instruments/76JY-TGM0-0" },
    related: { label: ["Pipe organ", "Pfeifenorgel"], href: "/organs/823P-N9FB-B" },
  },
];

const choices = Object.keys(topics) as Topic[];

export default function FeaturedRecords() {
  const { locale, t } = useUiLocale();
  const local = (value: Text) => value[locale === "de" ? 1 : 0];
  const [topic, setTopic] = useState<Topic | null>(() => {
    const query = new URLSearchParams(window.location.search).get("topic");
    return choices.find(key => key === query) ?? null;
  });
  const visible = topic ? selection.filter(item => item.topic === topic) : selection;

  function choose(key: Topic | null) {
    const url = new URL(window.location.href);
    if (key) url.searchParams.set("topic", key);
    else url.searchParams.delete("topic");
    window.history.replaceState(window.history.state, "", url);
    setTopic(key);
  }

  return <section className="record-guide" id="featured">
    <header>
      <h1>{t("shell.section.featured", "Featured records", "Ausgewählte Einträge")}</h1>
      <p>{t("featured.intro", "Trace an organ’s history, compare sources or explore a place on the map.", "Verfolgen Sie die Geschichte einer Orgel, vergleichen Sie Quellen oder erkunden Sie einen Ort auf der Karte.")}</p>
    </header>
    <div className="record-guide-topics" role="group" aria-label={t("featured.topics", "Filter by topic", "Nach Thema filtern")}>
      <button type="button" aria-pressed={topic === null} onClick={() => choose(null)}>{t("featured.all", "All", "Alle")}</button>
      {choices.map(key => <button key={key} type="button" aria-pressed={topic === key} onClick={() => choose(key)}>{local(topics[key])}</button>)}
      <span role="status">{t("featured.count", "{count, plural, one {# record} other {# records}}", "{count, plural, one {# Eintrag} other {# Einträge}}", { count: visible.length })}</span>
    </div>
    <ul className="record-guide-list">
      {visible.map(({ icon: Icon, title, detail, open, related, timeline, topic }) =>
        <li key={open.href} className={timeline ? "record-guide-lead" : undefined}>
          <div className="record-guide-body">
            <span className="record-guide-kind"><Icon size={16} aria-hidden="true" />{local(topics[topic])}</span>
            <h2>{local(title)}</h2>
            <p>{local(detail)}</p>
            <div className="record-guide-links">
              <a href={open.href}>{local(open.label)} <ArrowRight size={16} aria-hidden="true" /></a>
              {related && <a href={related.href}>{local(related.label)}</a>}
            </div>
          </div>
          {timeline && <ol>{timeline.map(({ date, label }) => <li key={date}><strong>{date}</strong><span>{local(label)}</span></li>)}</ol>}
        </li>)}
    </ul>
  </section>;
}
