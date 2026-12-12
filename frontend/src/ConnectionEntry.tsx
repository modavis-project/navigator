import { lazy, Suspense, useState } from "react";
import { Network } from "lucide-react";
import { useUiLocale } from "./uiLocale";
import { LoadingContent } from "./LoadingContent";
import "./connectionEntry.css";
import type { GraphFocus } from "./connectionTypes";

const ConnectionGraph = lazy(() => import("./Connections").then(module => ({ default: module.ConnectionGraph })));

export function ConnectionEntry({ id, label, type, kind }: {
  id: string; label: string; type: GraphFocus["type"]; kind: string;
}) {
  const { locale, t } = useUiLocale();
  const [open, setOpen] = useState(false);
  const title = t("shell.section.connections", "Connections", "Verbindungen");
  if (!id.startsWith("MDVS:ENTY:")) return null;
  return <details className="connection-entry" onToggle={event=>setOpen(event.currentTarget.open)}>
    <summary><Network size={18} aria-hidden="true"/><strong>{title}</strong>
      <span>{type === "actor"
        ? t("connections.actorIntro","Explore organs, people and sources","Orgeln, Personen und Quellen erkunden")
        : t("connections.organIntro","Explore builders, events and places","Orgelbauer, Ereignisse und Orte erkunden")}</span>
    </summary>
    {open && <Suspense fallback={<LoadingContent kind="article" label={title}/>}>
      <ConnectionGraph key={id} focus={{id,label,kind:type === "organ" && locale === "de" ? "Orgel" : kind,type,href:location.pathname}} de={locale === "de"} />
    </Suspense>}
  </details>;
}
